"""只替代媒体流探测；交付登记、原件字节、专项台账和 CLI 均在虚构作品实跑。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import unittest
from unittest.mock import patch

from muxia import delivery, special, special_delivery, stages, storage
from tests.workflow import test_special_commands as commands


class DeliveryRecovery(unittest.TestCase):
    call = commands.SpecialCommands.call
    configure = commands.SpecialCommands.configure

    def setUp(self):
        commands.SpecialCommands.setUp(self)
        self.args = self.root, 'EP01', self.topic
        self.run = stages.open_stage(self.root, '07', 'EP01')['run_id']
        stages.answer_stage(self.root, self.run, 'human', '按演练要求审片', 'EP01')
        self.file = self.root/'分集/EP01/交付/手剪/虚构短片.mp4'
        self.file.parent.mkdir(parents=True)
        self.original = b'fictional movie A'
        self.file.write_bytes(self.original)
        self.review = self.register()
        self.file.unlink()
        self.branch = dict(version='v1', entry='wide')
        self.config = self.configure(self.book().head, 'yes', 'yes', *self.rules)

    def register(self, version='v1', path=None, verdict='approve', size=(80,60)):
        info = dict(width=size[0], height=size[1], container='mp4', duration_ms=1000,
                    fps='25/1', video_codec='h264', decoded=True)
        with patch.object(delivery, '_technical', return_value=info):
            return delivery.review(self.root, 'EP01', self.run, version,
                                   (path or self.file).relative_to(self.root).as_posix(),
                                   'human', 'human', verdict, '合成画面', '无声样例',
                                   silent=True, edit_note='手剪演练')

    def book(self):
        return special.Ledger(*self.args)

    def state(self):
        return self.call('special', 'context', *self.scope, '--version', 'v1', '--entry', 'wide')

    def grant(self, setting='yes'):
        return self.configure(self.book().head, 'yes', 'yes', '--auto-close-delivery', setting)

    def action(self, name='report-missing', *, error=False, head=None, review=None, **kwargs):
        before = self.book()
        branch = self.branch | kwargs
        result = self.call('special', name, *self.scope, '--version', branch['version'], '--entry',
                           branch['entry'], '--expect', head or before.head, '--review',
                           review or self.review['id'], error=error)
        if error:
            self.assertEqual(before.original, self.book().original)
        return result

    def test_single_decision_and_invalidation(self):
        self.assertFalse(self.state()['auto_close_delivery'])
        self.action()
        self.assertFalse(self.action()['changed'])
        self.assertEqual(self.state()['pending'][0]['observed'], 'missing')
        self.file.write_bytes(self.original)
        self.action('close-restored', error=True)
        old = self.grant()
        self.assertEqual(self.state()['pending'][0]['observed'], 'matched')
        self.assertEqual(self.book().head, old['head'])
        self.action('close-restored')
        self.action('close-restored', head=old['head'], error=True)
        self.action('close-restored', error=True)
        self.assertFalse(self.state()['pending'])
        log = self.book().log
        self.assertEqual(sum('closure' in e for e in log), 1)
        gap = next(e['missing_delivery'] for e in log if 'missing_delivery' in e)
        self.assertEqual(gap['review'], self.review['id'])
        self.assertEqual(log[-1]['closure']['proof'], gap['original'])
        self.assertEqual(log[-1]['closure']['actor'], 'ai')
        self.assertEqual(gap['original']['original']['sha256'], hashlib.sha256(self.original).hexdigest())
        self.grant('no')
        self.assertEqual(self.book().log[:-1], log)
        self.assertFalse(self.state()['pending'])
        self.file.write_bytes(b'fictional movie B')
        now = self.state()
        self.assertTrue(now['needs_recheck'])
        self.assertEqual(now['pending'][0]['status'], 'recheck')
        self.assertEqual(now['pending'][0]['observed'], 'changed')
        self.assertEqual(self.book().log[:-1], log)

    def test_same_review_lost_again_is_a_new_observation(self):
        self.grant()
        first=self.book()
        for count in (1,2):
            self.assertTrue(self.action()['changed'])
            self.assertFalse(self.action()['changed'])
            self.assertEqual(self.state()['pending'][0]['status'],'pending')
            self.file.write_bytes(self.original)
            self.action('close-restored')
            self.assertFalse(self.state()['pending'])
            log=self.book().log
            self.assertEqual(log[:-2*count],first.log)
            self.assertEqual(sum('closure' in e for e in log),count)
            self.assertEqual(sum('missing_delivery' in e for e in log),count)
            self.file.unlink()
        self.action(head=first.head,error=True)

    def test_return_to_original_run_and_rule_guard(self):
        self.grant()
        self.action()
        later=stages.open_stage(self.root,'06','EP01')['run_id']
        stages.answer_stage(self.root,later,'human','虚构剪辑调整','EP01')
        ref=dict(path=self.review['path'],sha256=self.review['sha256'])

        def review(run):
            row=dict(branch=self.branch,run=run,evidence={'paper':ref},facts={},issues={})
            special.save(*self.args,expect=self.book().head,reviews=[row])

        self.file.write_bytes(self.original)
        review(later)
        self.action('close-restored',error=True)
        review(self.run)
        self.action('close-restored')
        self.assertFalse(self.state()['pending'])
        self.file.unlink()
        self.action()
        self.file.write_bytes(self.original)
        # 同一规则更换又切回，原有销项依据仍失效。
        before=self.book()
        cfg=dict(before.config)
        cfg.pop('auto_close_delivery')
        for item in (dict(cfg,source='0'*64),cfg):
            special.save(*self.args,expect=self.book().head,config=item)
        self.grant()
        review(self.run)
        self.action('close-restored',error=True)
        self.assertTrue(self.state()['needs_recheck'])

    def test_no_self_report_or_unrelated_proof(self):
        self.grant()
        self.file.write_bytes(self.original)
        self.action(error=True)
        self.action('close-restored', error=True)
        self.file.unlink()
        self.action()
        self.action('close-restored', error=True)
        self.file.write_bytes(b'fictional movie B')
        self.action('close-restored', error=True)
        self.file.write_bytes(self.original)
        gap = self.book().log[-1]['missing_delivery']
        note = special_delivery.decision(gap)
        with self.assertRaises(ValueError):
            special.save(*self.args, expect=self.book().head, closure=note)
        with self.assertRaises(ValueError):
            special.save(*self.args, expect=self.book().head,
                         closure=dict(note,actor='human',proof=gap['registration']))
        self.call('special','resolve',*self.scope,'--version','v1','--entry','wide',
                  '--expect',self.book().head,'--actor','ai','--reason','自报找回',
                  '--issue',note['issue'],'--proof',self.review['path'],
                  '--sha256',self.review['sha256'],error=True)
        self.assertEqual(len(self.state()['pending']),1)

    def test_scope_stale_head_and_revocation(self):
        self.action(entry='tall',error=True)
        self.action(version='v2',error=True)
        self.action(review='0'*64,error=True)
        self.action()
        self.file.write_bytes(self.original)
        before=self.grant()
        self.action('close-restored', entry='tall', error=True)
        self.action('close-restored', version='v2', error=True)
        self.configure(before['head'],'yes','no')
        self.configure(self.book().head,'yes','yes')
        self.assertFalse(self.state()['auto_close_delivery'])
        self.action('close-restored',head=before['head'],error=True)
        self.action('close-restored',error=True)
        b=self.book()
        with self.assertRaises(ValueError):
            special.save(*self.args,expect=b.head,config=dict(b.config,auto_close_delivery=True))
        self.assertEqual(self.book().original,b.original)
        self.grant()
        stages.pause_stage(self.root,self.run,'EP01')
        self.action('close-restored',error=True)

    def test_old_config_cannot_restore_revoked_grant(self):
        self.grant()
        old = self.book()
        revoked = self.grant('no')
        result = special.configure(old, expect=revoked['head'], enabled=True, allow_save=True)
        self.assertFalse(result['changed'])
        current = self.book()
        current.config['auto_close_delivery'] = True
        special.configure(current, expect=current.head, enabled=True, allow_save=True)
        self.assertFalse(self.state()['auto_close_delivery'])

    def test_old_manual_mixed_and_approval_items_cannot_be_retyped(self):
        self.grant()
        code = special_delivery.issue_id(self.review['id'])
        ref = dict(path=self.review['path'],sha256=self.review['sha256'])
        other = dict(summary='本人确认画面',refs=['paper'],approval_object='署名')
        row = dict(branch=self.branch,run=self.run,evidence={'paper':ref},facts={},
                   issues={code:dict(summary='找回并看完', refs=['paper']), 'approval':other})
        special.save(*self.args,expect=self.book().head,reviews=[row])
        self.action(error=True)
        self.file.write_bytes(self.original)
        self.action('close-restored', error=True)
        for issue in (code, 'approval'):
            note = dict(branch=self.branch,issue=issue,proof={'original':ref},reason='已完成',actor='ai')
            with self.assertRaises(ValueError):
                special.save(*self.args,expect=self.book().head,closure=note)
        self.assertEqual(len(self.state()['pending']),2)

    def test_later_review_for_same_path_or_bytes(self):
        self.grant()
        self.action()
        self.file.write_bytes(b'another film')
        self.register('v2')
        self.file.write_bytes(self.original)
        self.action('close-restored',error=True)
        self.assertTrue(self.state()['needs_recheck'])

    def test_same_bytes_reviewed_elsewhere_and_rejected(self):
        self.grant()
        self.action()
        self.file.write_bytes(self.original)
        other = self.file.with_name('复制.mp4')
        other.write_bytes(self.original)
        self.register('v2',other,'revise')
        self.action('close-restored',error=True)

    def test_unreadable_not_missing_and_missing_registration(self):
        with patch('muxia.special_evidence._open',side_effect=PermissionError):
            self.action(error=True)
        other = self.file.with_name('副本.mp4')
        other.write_bytes(self.original)
        self.file.symlink_to(other)
        self.action(error=True)
        self.file.unlink()
        os.link(other,self.file)
        self.action(error=True)
        self.file.unlink()
        (self.root/self.review['path']).unlink()
        self.action(error=True)

    def test_registration_changed_after_closure(self):
        self.grant()
        self.action()
        self.file.write_bytes(self.original)
        self.action('close-restored')
        (self.root/self.review['path']).write_bytes(b'changed')
        state = self.state()
        self.assertEqual(state['pending'][0]['status'],'recheck')
        self.assertTrue(state['needs_recheck'])

    def test_new_round_does_not_erase_prior_decision(self):
        self.grant()
        self.action()
        self.file.write_bytes(self.original)
        self.action('close-restored')
        old = self.book()
        later = stages.open_stage(self.root, '06', 'EP01')['run_id']
        stages.answer_stage(self.root, later, 'human', '虚构剪辑调整', 'EP01')
        ref = dict(path=self.review['path'], sha256=self.review['sha256'])
        special.save(*self.args, expect=old.head, reviews=[
            dict(branch=self.branch, run=later, evidence={'paper': ref}, facts={}, issues={})])
        check = self.state()['pending'][0]
        self.assertEqual(check['status'], 'recheck')
        self.assertEqual(check['resolution'], old.log[-1]['closure'])
        self.action('close-restored', error=True)

    def test_failure_retry_and_concurrent_close(self):
        self.grant()
        self.action()
        self.file.write_bytes(self.original)
        book=self.book()
        def close():
            return special.delivery_action(*self.args,expect=book.head,**self.branch,
                                           review=self.review['id'],action='close-restored')
        with patch.object(storage,'atomic_write',side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                close()
        self.assertEqual(book.original,self.book().original)
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls=[pool.submit(close) for _ in range(2)]
        self.assertEqual(sum(c.exception() is None for c in calls),1)
        self.assertEqual(sum('closure' in e for e in self.book().log),1)

    def test_isolated_episode_and_other_decisions(self):
        ref = dict(path=self.review['path'], sha256=self.review['sha256'])
        row = dict(branch=self.branch, run=self.run, evidence={'paper':ref}, facts={},
                   issues={'watch':dict(summary='本人实看', refs=['paper'])})
        special.save(*self.args,expect=self.book().head,reviews=[row])
        self.grant()
        self.action()
        self.file.write_bytes(self.original)
        other = (self.root, 'EP02', self.topic)
        start = special.Ledger(*other)
        special.configure(start, enabled=True, allow_save=True, expect=start.head,
                          auto_close_delivery=True, edition='test', source='a'*64)
        other_head = special.Ledger(*other).head
        for op in ('report-missing','close-restored'):
            with self.assertRaises(ValueError):
                special.delivery_action(*other,expect=other_head,**self.branch,
                                        review=self.review['id'],action=op)
        self.action('close-restored')
        self.assertEqual([v['id'] for v in self.state()['pending']], ['watch'])
        self.assertEqual(other_head, special.Ledger(*other).head)
        self.assertEqual(self.book().current['v1','wide',None][1], row)

    def test_legacy_ai_history_and_manual_resolution(self):
        # 模拟在先格式的已记旧决定；保留历史，但不允许通过旧入口再提交一个 AI 决定。
        ref = dict(path=self.review['path'], sha256=self.review['sha256'])
        row = dict(branch=self.branch, run=self.run, evidence={'paper':ref}, facts={},
                   issues={'old':dict(summary='人工待核', refs=['paper'])})
        special.save(*self.args,expect=self.book().head,reviews=[row])
        note = dict(branch=self.branch, actor='ai', issue='old', reason='既有决定', proof={'paper':ref})
        b = self.book()
        legacy = b.document()
        event = dict(at=b.log[-1]['at'], base=b.head, closure=note)
        legacy['log'].append(event)
        legacy['head'] = special.digest(event)
        b.path.write_text(json.dumps(legacy),encoding='utf-8')
        self.assertEqual(self.book().log[-1]['closure'],note)
        self.action()
        self.file.write_bytes(self.original)
        item = self.state()['pending'][0]
        self.call('special','resolve',*self.scope,'--version','v1','--entry','wide',
                  '--actor','human','--issue',item['id'],'--proof',self.review['candidate']['path'],
                  '--sha256',self.review['candidate']['sha256'],'--reason','本人已复核找回的原件',
                  '--expect',self.book().head)
        self.assertFalse(self.state()['pending'])
        self.assertEqual(self.book().log[-1]['closure']['actor'],'human')
        self.assertEqual(self.book().log[:-2],legacy['log'])

    def test_swapped_before_commit(self):
        self.grant()
        self.action()
        self.file.write_bytes(self.original)
        original = special.Ledger._append
        def append(book, event):
            original(book, event)
            if 'closure' in event:
                self.file.write_bytes(b'different')
        with patch.object(special.Ledger, '_append',append):
            self.action('close-restored',error=True)
        self.assertEqual(self.state()['pending'][0]['observed'],'changed')

    def test_square_or_unapproved_review_cannot_open(self):
        for version,size,verdict in [('v2',(64,64),'approve'),('v3',(40,30),'revise')]:
            self.file.write_bytes(version.encode())
            item = self.register(version,verdict=verdict,size=size)
            self.file.unlink()
            self.action(version=version,review=item['id'],error=True)

    def test_recovery_cannot_serve_as_an_ordinary_open_issue(self):
        self.action()
        book = self.book()
        code = self.state()['pending'][0]['id']
        for direct in (True, False):
            branch = self.branch if direct else dict(self.branch, target='scene1')
            work = {k:special.digest(v) for k,v in dict(project=book.identity['project'],
                    episode=book.identity['episode'], **branch).items()}
            origin = special.digest({k:work.get(k) for k in ('project','episode','entry','target','version')})
            record = dict(schema='local/1',edition=self.rules[1],source=self.rules[3],work=work,
                          gaps=[],retired=[],refs={},open=[code if direct else 'watch'],
                          extent=dict(level=2, dimensions=[], origin=origin))
            record['digest'] = special.digest(record)
            row = dict(branch=branch, run=self.run, evidence=book.log[-1]['missing_delivery']['registration'],
                       facts={}, issues={}, record=record)
            if not direct:
                row['linked'] = {'watch': dict(branch=self.branch, issue=code)}
            with self.subTest(direct=direct), self.assertRaisesRegex(ValueError,'普通'):
                special.save(*self.args,expect=book.head,reviews=[row])
            self.assertEqual(book.head,self.book().head)
