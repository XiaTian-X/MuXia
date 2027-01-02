"""虚构旧样片与复盘登记。仅核对档案和操作流程，不以测试字节代替实看。"""
from contextlib import ExitStack
from hashlib import sha256
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from muxia import notice_policy, project, special, stages
from tests.workflow import test_notice, test_special_commands as commands, test_special_delivery


class Supersession(unittest.TestCase):
    call = commands.SpecialCommands.call
    configure = commands.SpecialCommands.configure
    snapshot = commands.SpecialCommands.snapshot

    def setUp(self):
        home = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, USERPROFILE=home))
        commands.SpecialCommands.setUp(self)
        self.args = self.root, 'EP01', self.topic
        run = stages.open_stage(self.root, '03', 'EP01')['run_id']
        stages.answer_stage(self.root, run, 'human', '旧版排镜', 'EP01')
        self.board = '分集/EP01/试排.txt'
        self.backup = '分集/EP01/留底.txt'
        self.movie = '分集/EP01/横版.mp4'
        self.memo = '分集/EP01/结论.md'
        for path, raw in ((self.board, b'draft'), (self.backup, b'draft'),
                          (self.movie, b'wide v2'), (self.memo, b'v2 chosen')):
            (self.root / path).write_bytes(raw)
        ref = dict(path=self.board, sha256=sha256(b'draft').hexdigest())
        self.issue = 'version/line/approved'
        self.rows = []
        for entry in ('wide', 'tall'):
            branch = dict(version='v1', entry=entry)
            for obj in ({}, {'target': 'SH01'}):
                issue = dict(summary='旧版台词待核', refs=['board'])
                if obj:
                    issue.update(approval_object='SH01/L1', approval_ref='board')
                self.rows.append(dict(branch=branch | obj, run=run, evidence={'board': ref},
                                      facts={}, issues={self.issue: issue}))
        cfg = dict(enabled=True, allow_save=True, edition='test1', source='1' * 64)
        special.save(*self.args, expect=self.book().head, config=cfg, reviews=self.rows)
        self.run = stages.open_stage(self.root, '09', 'EP01')['run_id']
        stages.answer_stage(self.root, self.run, 'collaborative', '一起复盘', 'EP01',
                            '决定采用', '实看复核', 'human', '逐项登记')
        self.review = self.register(self.movie, '复核/v2/wide', 'ai')
        self.obj = f'取代/{self.topic}/v1/wide/SH01/v2/{self.issue}'
        self.decision = self.register(self.memo, self.obj, 'human')
        self.where = ['--version', 'v1', '--entry', 'wide', '--issue', self.issue,
                      '--actor', 'human', '--reason', '按新版结案，保留原记录']
        self.shot = ['--target', 'SH01']
        self.by = ['--by-version', 'v2', '--review', self.review, '--decision', self.decision]
        self.take = ['special', 'supersede', *self.scope, *self.where, *self.shot, *self.by]
        self.reopen = ['special', 'reopen', *self.scope, *self.where, *self.shot]

    def book(self):
        return special.Ledger(*self.args)

    def register(self, path, obj, actor, verdict='registered'):
        return self.call('stage', 'review', *self.first, '--run', self.run, '--artifact', path,
                         '--object', obj, '--reviewer', actor, '--verdict', verdict,
                         '--evidence', '虚构换版演练')['sequence']

    def context(self, entry='wide', shot=True):
        return self.call('special', 'context', *self.scope, '--version', 'v1', '--entry', entry,
                         *(self.shot if shot else ['--whole']))

    def preview(self, args, *, error=False):
        before = self.snapshot()
        result = self.call(*args, error=error)
        self.assertEqual(before, self.snapshot())
        if not error:
            return result['expect']

    def apply(self, args):
        self.call(*args, '--apply', '--expect', self.preview(args))

    def test_exact_scope_no_old_approval_and_explicit_reopen(self):
        history = self.book().log
        record = project.open_record(self.root, 'EP01')
        self.preview(self.reopen, error=True)
        self.apply(self.take)
        self.assertEqual(self.book().log[:-1], history)
        self.assertEqual(project.open_record(self.root, 'EP01'), record)
        state = self.context()
        item, = state['current']['items']
        self.assertEqual((item['status'], item['disposition']), ('resolved', 'superseded'))
        self.assertIn('supersession', item)
        self.assertFalse(state['pending'] or self.context(shot=False)['related'])
        self.assertTrue(state['related'] and self.context('tall')['pending'])
        self.preview(self.take, error=True)
        self.apply(self.reopen)
        self.assertEqual(self.book().log[:-2], history)
        self.assertTrue(self.context()['pending'] and self.context(shot=False)['related'])
        self.preview(self.reopen, error=True)
        self.preview(self.take, error=True)
        self.call('special', 'resolve', *self.scope, *self.where, *self.shot,
                  '--expect', self.book().head, '--proof', self.board,
                  '--sha256', sha256(b'draft').hexdigest(), '--approval', self.decision, error=True)

    def test_whole_does_not_take_shot_or_other_entry(self):
        whole = self.register(self.memo, self.obj.replace('/SH01/', '//'), 'human')
        self.preview([*self.take[:-1], whole], error=True)
        self.apply(['special', 'supersede', *self.scope, *self.where, *self.by[:-1], whole])
        self.assertFalse(self.context(shot=False)['pending'])
        self.assertTrue(self.context()['pending'] and self.context('tall', shot=False)['pending'])

    def test_corrected_other_entry_no_longer_claims_same_movie(self):
        self.register(self.movie, '复核/v2/tall', 'ai')
        self.preview(self.take, error=True)
        other = '分集/EP01/竖版.mp4'
        (self.root / other).write_bytes(b'tall v2')
        self.register(other, '复核/v2/tall', 'ai')
        self.apply(self.take)
        self.assertFalse(self.context()['pending'])
        self.assertTrue(self.context('tall')['pending'])

    def test_changed_original_needs_exact_archive_and_proof_changes_reopen(self):
        (self.root / self.board).write_bytes(b'next board')
        self.preview(self.take, error=True)
        for original in ('board=' + self.memo, 'missing=' + self.backup, 'board=../outside.txt'):
            self.preview([*self.take, '--original', original], error=True)
        self.apply([*self.take, '--original', 'board=' + self.backup])
        self.assertFalse(self.context()['pending'])
        for path in (self.backup, self.movie, self.memo):
            with self.subTest(path=path):
                original = (self.root / path).read_bytes()
                (self.root / path).write_bytes(b'changed')
                self.assertEqual(self.context()['pending'][0]['status'], 'reopened')
                (self.root / path).write_bytes(original)
                self.assertFalse(self.context()['pending'])
        self.register(self.movie, '复核/v2/wide', 'human', 'revise')
        self.assertTrue(self.context()['pending'])

    def test_broken_evidence_at_apply_and_updated_registration_afterwards(self):
        token = self.preview(self.take)
        path = self.root / self.movie
        old = path.read_bytes()
        path.unlink()
        self.preview([*self.take, '--apply', '--expect', token], error=True)
        path.write_bytes(old)
        self.apply(self.take)
        receipt = self.book().log
        # 只更改制作记录里的本人决定。两份文件和专项历史仍完全相同。
        def change(record):
            row = record['stage_runs'][-1]['assessments'][-1]
            self.assertEqual(row['sequence'], self.decision)
            row['object'] = self.obj.replace('SH01', 'SH02')

        project.edit_record(self.root, 'EP01', change)
        self.assertEqual(self.context()['pending'][0]['status'], 'reopened')
        self.assertEqual(self.book().log, receipt)

    def test_wrong_version_decision_entry_or_reviewer(self):
        for flag, value in (('--version', 'v0'), ('--by-version', 'v1'), ('--by-version', 'v3'),
                            ('--entry', 'tall'), ('--issue', 'color'), ('--target', 'SH02'),
                            ('--actor', 'ai'), ('--review', self.decision), ('--decision', self.review)):
            with self.subTest(flag=flag, value=value):
                args = self.take.copy()
                args[args.index(flag) + 1] = value
                self.preview(args, error=True)
        self.preview([*self.take[:-1], self.register(self.memo, self.obj, 'ai')], error=True)

    def test_bound_expect_permission_and_unchanged_history_on_failure(self):
        token = self.preview(self.take)
        self.preview([*self.take, '--apply'], error=True)
        edited = self.take.copy()
        edited[edited.index('--reason') + 1] = '另一份决定'
        self.preview([*edited, '--apply', '--expect', token], error=True)
        self.configure(self.book().head, 'yes', 'no')
        self.preview(self.take, error=True)
        self.preview([*self.take, '--apply', '--expect', token], error=True)
        self.configure(self.book().head, 'yes', 'yes')
        self.preview([*self.take, '--apply', '--expect', token], error=True)
        self.apply(self.take)
        self.configure(self.book().head, 'no', 'no')
        self.preview(self.reopen, error=True)

    def test_reopen_needs_a_decision_newer_than_the_reopening(self):
        self.apply(self.take)
        video = '分集/EP01/再剪.mp4'
        (self.root / video).write_bytes(b'new edit')
        review = self.register(video, '复核/v3/wide', 'ai')
        obj = self.obj.replace('/v2/', '/v3/')
        decision = self.register(self.memo, obj, 'human')
        newer = [*self.take[:-6], '--by-version', 'v3', '--review', review, '--decision', decision]
        # 在撤回前已经登记的另一版不能拿来当作撤回后的新决定。
        self.assertTrue(self.context()['pending'])
        self.apply(self.reopen)
        self.preview(newer, error=True)
        new_note = '分集/EP01/再次决定.md'
        (self.root / new_note).write_bytes(b'new decision')
        self.apply([*newer[:-1], self.register(new_note, obj, 'human')])
        self.assertFalse(self.context()['pending'])

    def test_later_parent_conflict_preserves_history_but_reopens(self):
        self.apply(self.take)
        before = self.book().log
        preview = self.call('special', 'context', *self.scope, '--version', 'v1', '--entry', 'wide',
                            *self.shot, '--previous-version', 'v2')
        self.assertTrue(preview['pending'] and preview['needs_recheck'])
        self.assertFalse(self.context()['pending'])
        row = dict(self.rows[1], previous_version='v2')
        special.save(*self.args, expect=self.book().head, reviews=[row])
        state = self.context()
        self.assertTrue(state['needs_recheck'])
        self.assertEqual(state['pending'][0]['status'], 'reopened')
        self.assertEqual(self.book().log[:-1], before)
        self.apply(self.reopen)

    def test_do_not_reuse_an_older_decision_for_another_version(self):
        other = '分集/EP01/另一版.mp4'
        (self.root / other).write_bytes(b'other edit')
        review = self.register(other, '复核/v3/wide', 'ai')
        decision = self.register(self.memo, self.obj.replace('/v2/', '/v3/'), 'human')
        self.preview(self.take, error=True)
        self.apply([*self.take[:-6], '--by-version', 'v3', '--review', review, '--decision', decision])
        self.apply(self.reopen)
        self.preview(self.take, error=True)

    def test_mutually_superseding_versions_are_not_valid(self):
        self.apply(self.take)
        row = dict(self.rows[1], branch=dict(self.rows[1]['branch'], version='v2'))
        special.save(*self.args, expect=self.book().head, reviews=[row])
        review = self.register(self.movie, '复核/v1/wide', 'ai')
        obj = f'取代/{self.topic}/v2/wide/SH01/v1/{self.issue}'
        decision = self.register(self.memo, obj, 'human')
        reverse = [*self.take[:-6], '--by-version', 'v1', '--review', review, '--decision', decision]
        reverse[reverse.index('--version') + 1] = 'v2'
        self.preview(reverse, error=True)
        self.assertFalse(self.context()['pending'])

    def test_changing_version_name_cannot_relabel_the_same_movie(self):
        self.register(self.movie, '复核/v3/tall', 'ai')
        self.preview(self.take, error=True)

    def test_context_distinguishes_old_sources_from_pending_items(self):
        (self.root / self.board).write_bytes(b'latest draft')
        self.apply([*self.take, '--original', 'board=' + self.backup])
        text = self.call('special', 'context', *self.scope, '--version', 'v1', '--entry', 'wide',
                         *self.shot, human=True)
        self.assertIn('本项待核 0', text)
        self.assertIn('关联待核 1', text)
        self.assertIn('未追认', text)
        self.assertIn('依据变化', text)
        prior = self.call('special', 'context', *self.scope, '--version', 'v1', '--entry', 'wide',
                          *self.shot, '--previous-version', 'v0', human=True)
        self.assertIn('无法确认前版', prior)
        self.assertIn('本项待核 0', prior)
        self.assertIn('待核数只统计已找回的记录', prior)

    def test_formal_adoption_and_missing_deliveries_cannot_be_superseded(self):
        for case in (test_notice.Adoption(), test_special_delivery.DeliveryRecovery()):
            with self.subTest(case=type(case).__name__), ExitStack() as cleanup:
                cleanup.callback(case.doCleanups)
                case.setUp()
                if isinstance(case, test_notice.Adoption):
                    case.consent()
                    case.new()
                    case.start()
                    case.check(ticket=case.check(version='v1')['expect'], version='v1')
                    topic = notice_policy.TOPIC
                    blocked = '正式|旧专项'
                else:
                    case.action()
                    topic = case.topic
                    blocked = '普通专项|交付|缺件'
                pending, = special.select(case.book(), version='v1', entry='wide')['pending']
                old = case.book().log
                error = self.call('special', 'supersede', case.root, '--episode', 'EP01', '--topic', topic,
                                  '--version', 'v1', '--entry', 'wide', '--issue', pending['id'],
                                  '--actor', 'human', '--reason', '换版', *self.by, error=True)
                self.assertRegex(error['message'], blocked)
                self.assertEqual(case.book().log, old)
