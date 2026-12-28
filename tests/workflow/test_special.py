"""虚构的专项核查、分支引用、决定与恢复。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from muxia import project, special, stages, storage


class ReviewHistory(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()/'排练'
        project.init_project(self.root)
        project.add_episode(self.root,'EP01')
        self.args = self.root,'EP01','continuity'
        self.run = stages.open_stage(self.root,'03','EP01')['run_id']
        stages.answer_stage(self.root,self.run,'human','我来排镜','EP01')
        self.config = dict(enabled=True,allow_save=True,edition='test1',source='1'*64)
        self.wide = dict(version='v2',entry='wide')
        self.shot = dict(self.wide,target='scene1')
        self.tall = dict(self.shot,entry='tall')
        self.ref = self.write('排练稿.txt','合成输入')
        self.proof = self.write('独立核对.txt','第一份观察')

    def write(self,path,text):
        raw = text.encode()
        (self.root/path).write_bytes(raw)
        return dict(path=path,sha256=sha256(raw).hexdigest())

    def book(self):
        return special.Ledger(*self.args)

    def save(self,**changes):
        return special.save(*self.args,expect=self.book().head,**changes)

    def row(self,branch,problem=True):
        issues = {'caption':dict(summary='核实提示位置',refs=['draft'])} if problem else {}
        return dict(branch=branch,run=self.run,evidence={'draft':self.ref},issues=issues,facts={})

    def close(self,branch,**opts):
        return dict(branch=branch,actor='human',issue='caption',proof={'proof':self.proof},
                    reason='对照该版实际落点',**opts)

    def record(self,row):
        work={k:special.digest(v) for k,v in dict(
            **{k:self.book().identity[k] for k in ('project','episode')},**row['branch']).items()}
        origin={k:work.get(k) for k in ('project','episode','version','entry','target')}
        data=dict(schema='local/1',edition='test1',source='1'*64,work=work,refs={},gaps=[],
                  retired=[],open=list(row['issues']),extent=dict(level=2,dimensions=[],origin=special.digest(origin)))
        return dict(**data,digest=special.digest(data))

    def test_exact_focus_scope_and_reopen(self):
        rows=[self.row(self.wide,False),self.row(self.shot),self.row(self.tall)]
        self.save(config=self.config,reviews=rows,focus=self.shot)
        self.assertEqual(special.select(self.book())['requested'],self.shot)
        whole=special.select(self.book(),whole=True)
        self.assertEqual(whole['requested'],self.wide)
        self.assertEqual([x['branch'] for x in whole['related']],[self.shot])
        self.save(closure=self.close(self.shot))
        self.assertFalse(special.select(self.book(),whole=True)['related'])
        self.assertTrue(special.select(self.book(),**self.tall)['pending'])
        self.write(self.proof['path'],'证据替换')
        whole=special.select(self.book(),**self.wide)
        self.assertEqual(whole['related'][0]['status'],'reopened')
        self.assertTrue(whole['needs_recheck'])
        before=self.book().path.read_bytes()
        with self.assertRaises(ValueError):
            self.save(closure=self.close(self.shot))
        self.assertEqual(before,self.book().path.read_bytes())

    def test_prior_and_linked_issues_never_change_owner(self):
        old = dict(self.shot,version='v1')
        oldrow=self.row(old)
        new=dict(self.row(self.wide,False),previous_version='v1')
        self.save(config=self.config,reviews=[oldrow],focus=old)
        self.assertEqual(special.select(self.book(),**self.shot,previous_version='v1')['selection'],'prior')
        other=self.row(self.wide)
        new['record']=self.record(other)
        with self.assertRaises(ValueError):
            self.save(reviews=[new])
        new['linked']={'caption':dict(branch=old,issue='caption')}
        self.save(reviews=[new],focus=self.wide)
        current=special.select(self.book())
        self.assertEqual(current['related'][0]['branch'],old)
        self.assertFalse(current['pending'])
        with self.assertRaises(ValueError):
            self.save(closure=self.close(self.wide))
        self.save(closure=self.close(old))
        now=special.select(self.book())
        self.assertFalse(now['pending'] or now['related'])
        self.assertEqual(now['current']['record']['open'],['caption'])
        with self.assertRaises(ValueError):
            self.save(reviews=[dict(oldrow,previous_version='v2')])
        with self.assertRaises(ValueError):
            self.save(reviews=[self.row(self.wide,False)])

    def test_previous_version_belongs_to_one_entry_and_target(self):
        tall = dict(self.wide,entry='tall')
        rows = [self.row(dict(self.wide,version='v1')),self.row(dict(tall,version='v1')),
                self.row(dict(tall,version='v0')),dict(self.row(self.wide),previous_version='v1')]
        self.save(config=self.config,reviews=rows)
        for branch in (tall,self.shot):
            state = special.select(self.book(),**branch)
            self.assertIsNone(state['prior'])
            self.assertFalse(state['parent_missing'])
            self.assertEqual([x['branch'] for x in state['related']], [self.wide] if branch==self.shot else [])
        self.save(reviews=[dict(self.row(tall),previous_version='v0')])
        self.assertEqual(special.select(self.book(),**tall)['prior']['branch']['version'],'v0')
        self.assertEqual(special.select(self.book(),**self.wide)['prior']['branch']['version'],'v1')
        with self.assertRaisesRegex(ValueError,'前版'):
            special.select(self.book(),**tall,previous_version='v1')

    def test_legacy_inferred_and_linked_parent_need_confirmation(self):
        tall = dict(self.wide,entry='tall')
        old = dict(tall,version='v1')
        self.save(config=self.config,reviews=[self.row(old)])
        linked = dict(self.row(tall,False),record=self.record(self.row(tall)),
                      linked={'caption':dict(branch=old,issue='caption')})
        before = self.book()
        for row in (dict(self.row(self.wide),previous_version='v1'),linked,dict(linked,previous_version='v1')):
            # 旧历史既可能借用全局前版建立关联，也可能自动抄入了别支的前版号。
            before._append(dict(at='t',base=before.head,reviews=[row]))
            before.path.write_bytes(special.serialize(before))
            if row['branch']==tall:
                state=special.select(self.book(),**tall)
                self.assertTrue(state['parent_uncertain'] and state['needs_recheck'])
                self.assertIsNone(state['prior'])
                self.assertFalse(state['related'])
        self.assertFalse(special.select(self.book(),**self.wide)['parent_uncertain'])
        with self.assertRaisesRegex(ValueError,'关联'):
            self.save(reviews=[linked])
        self.assertTrue(self.save(reviews=[row])['changed'])
        state=special.select(self.book(),**tall)
        self.assertFalse(state['parent_uncertain'])
        self.assertEqual(state['prior']['branch'],old)
        self.assertEqual(self.book().log[:-1],before.log)
        self.assertFalse(self.save(reviews=[row])['changed'])

    def test_reject_bad_or_foreign_snapshot_and_session_material(self):
        row=self.row(self.shot)
        record=self.record(row)
        for candidate in (dict(record,session='local'),dict(record,receipt={}),dict(record,rules={}),
                          dict(record,digest='0'*64),self.record(self.row(self.tall))):
            with self.subTest(fields=list(candidate)),self.assertRaises(ValueError):
                self.save(config=self.config,reviews=[dict(row,record=candidate)])
        with self.assertRaises(ValueError):
            self.save(config=self.config,reviews=[dict(self.row(self.shot,False),record=record)])
        with self.assertRaises(ValueError):
            self.save(config=self.config,reviews=[row,row])
        self.assertFalse(self.book().path.exists())
        self.save(config=self.config,reviews=[dict(row,record=record)],focus=self.shot)
        self.assertEqual(special.select(self.book())['current']['record'],record)

    def test_approval_matches_exact_artifact(self):
        old=self.write('旧稿.txt','旧正文')
        decision=stages.review_artifact(self.root,'EP01',self.run,old['path'],'对白','human','approve','旧稿已查')
        row=self.row(self.shot)
        row['issues']['caption'].update(approval_object='对白',approval_ref='draft')
        row['evidence']['old']=old
        row['issues']['caption']['refs'].append('old')
        self.save(config=self.config,reviews=[row],focus=self.shot)
        bad=self.close(self.shot,approval=decision['sequence'])
        bad['proof']={'old':old}
        with self.assertRaisesRegex(ValueError,'批准'):
            self.save(closure=bad)
        def review(verdict):
            return stages.review_artifact(self.root,'EP01',self.run,self.ref['path'],'对白','human',verdict,'本稿另核')
        ok=self.close(self.shot,approval=review('approve')['sequence'])
        ok['proof']={'draft':self.ref}
        self.save(closure=ok)
        self.assertFalse(special.select(self.book())['pending'])
        review('revise')
        self.assertEqual(special.select(self.book())['pending'][0]['status'],'reopened')

    def test_copy_review_blocks_original_approval_but_cannot_approve_it(self):
        duplicate=self.write('副本.txt','合成输入')
        row=self.row(self.shot)
        row['issues']['caption']['approval_object']='字幕'
        self.save(config=self.config,reviews=[row],focus=self.shot)

        def review(ref, verdict, obj='字幕'):
            return stages.review_artifact(self.root,'EP01',self.run,ref['path'],obj,'human',verdict,'合成复查')

        def approve(ref):
            note=self.close(self.shot,approval=review(ref,'approve')['sequence'])
            note['proof']={'draft':ref}
            return note

        with self.assertRaisesRegex(ValueError,'批准'):
            self.save(closure=approve(duplicate))
        first=approve(self.ref)
        review(duplicate,'revise')
        with self.assertRaisesRegex(ValueError,'批准'):
            self.save(closure=first)
        self.save(closure=approve(self.ref))
        review(duplicate,'pending','另一事项')
        self.assertFalse(special.select(self.book())['pending'])
        review(duplicate,'pending')
        self.assertEqual(special.select(self.book())['pending'][0]['status'],'reopened')

    def test_readonly_settings_duplicate_fault_retry_and_concurrent_head(self):
        row=self.row(self.wide)
        self.save(config=dict(self.config,allow_save=False))
        with self.assertRaisesRegex(ValueError,'授权'):
            self.save(reviews=[row])
        start=self.book()
        original=start.path.read_bytes()
        with patch('muxia.storage.os.replace',side_effect=OSError('模拟中断')),self.assertRaises(OSError):
            self.save(config=self.config,reviews=[row])
        self.assertEqual(start.path.read_bytes(),original)
        self.assertEqual(self.book().head,start.head)
        def commit(branch):
            try:
                return special.save(*self.args,expect=start.head,config=self.config,
                                    reviews=[self.row(branch)],focus=branch)['changed']
            except ValueError as exc:
                self.assertIn('重新读取',str(exc))
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(commit,[self.wide,self.tall]),[True,False])
        book=self.book()
        self.assertEqual(len(book.current),1)
        unchanged=book.path.read_bytes()
        self.assertFalse(self.save(reviews=[self.row(book.focus)],focus=book.focus)['changed'])
        self.assertEqual(book.path.read_bytes(),unchanged)
        self.save(config=dict(self.config,enabled=False,allow_save=False))
        self.assertEqual(self.book().context()['state'],'disabled')
        self.assertEqual(special.discover(self.root,'EP01'),[])
        self.save(config=self.config)
        self.assertEqual(special.select(self.book())['requested'],book.focus)

    def test_damaged_history_and_moved_episode_cannot_be_overwritten(self):
        self.save(config=self.config,reviews=[self.row(self.wide)])
        book=self.book()
        old=self.root/'分集/EP01'
        moved=self.root/'分集/旧目录'
        old.rename(moved)
        project.add_episode(self.root,'EP01')
        with self.assertRaises(ValueError):
            self.book()
        (self.root/'分集/EP01').rename(self.root/'分集/临时')
        moved.rename(old)
        self.assertEqual(self.book().head,book.head)
        broken=book.path.read_bytes().replace(b'caption',b'invalid')
        book.path.write_bytes(broken)
        self.assertEqual(special.discover(self.root,'EP01')[0]['state'],'inconsistent')
        with self.assertRaises(ValueError):
            special.save(*self.args,expect=book.head,config=self.config)
        self.assertEqual(book.path.read_bytes(),broken)

    def test_similarly_named_approvals_are_scoped_and_registration_is_not_a_vote(self):
        def approve(branch,proof):
            row=self.row(branch)
            row['evidence']['draft']=proof
            row['issues']['caption']['approval_object']='字幕'
            self.save(config=self.config,reviews=[row])
            vote=stages.review_artifact(self.root,'EP01',self.run,proof['path'],'字幕','human','approve','实查本画幅')
            note=self.close(branch,approval=vote['sequence'])
            note['proof']={'caption':proof}
            self.save(closure=note)
        other=self.write('另一个画幅.txt','另一份')
        approve(self.shot,self.ref)
        approve(self.tall,other)
        stages.review_artifact(self.root,'EP01',self.run,self.ref['path'],'字幕','human','registered','核对收件')
        self.assertTrue(all(not special.select(self.book(),**k)['pending'] for k in [self.shot,self.tall]))
        stages.review_artifact(self.root,'EP01',self.run,other['path'],'字幕','human','revise','本版要改')
        self.assertFalse(special.select(self.book(),**self.shot)['pending'])
        self.assertEqual(special.select(self.book(),**self.tall)['pending'][0]['status'],'reopened')

    def test_old_basis_omitted_after_resolution_cannot_be_restored_implicitly(self):
        row=self.row(self.wide)
        self.save(config=self.config,reviews=[row],focus=self.wide)
        self.save(closure=self.close(self.wide))
        other=dict(self.row(self.wide,False),evidence={'new_draft':self.write('另稿.md','新内容')})
        for changed in (other,self.row(self.wide,False)):
            self.save(reviews=[changed])
            ctx=special.select(self.book())
            self.assertTrue(ctx['needs_recheck'])
            self.assertEqual(ctx['pending'][0]['status'],'reopened')
            with self.assertRaisesRegex(ValueError,'已失效'):
                self.save(closure=self.close(self.wide))
        self.save(reviews=[row])
        self.assertEqual(special.select(self.book())['pending'][0]['status'],'reopened')
        self.save(closure=self.close(self.wide))

    def test_rule_generation_and_paused_round_block_old_closures(self):
        rows=[self.row(self.wide),self.row(self.tall)]
        rows[0]['record']=self.record(rows[0])
        self.save(config=self.config,reviews=rows,focus=self.wide)
        self.save(closure=self.close(self.tall))
        for config in [dict(self.config,edition='test2',source='2'*64),self.config]:
            self.save(config=config)
            for branch in (self.wide,self.tall):
                ctx=special.select(self.book(),**branch)
                self.assertTrue(ctx['needs_recheck'] and ctx['current']['rules_changed'])
                with self.assertRaisesRegex(ValueError,'已失效'):
                    self.save(closure=self.close(branch))
        self.assertTrue(self.save(reviews=rows)['changed'])
        self.assertEqual(special.select(self.book(),**self.tall)['pending'][0]['status'],'reopened')
        self.save(closure=self.close(self.tall))
        stages.pause_stage(self.root,self.run,'EP01')
        self.assertTrue(special.select(self.book(),**self.tall)['needs_recheck'])
        with self.assertRaisesRegex(ValueError,'已失效'):
            self.save(closure=self.close(self.wide))

    def test_never_replaces_a_newly_occupied_location(self):
        b=self.book()
        verify=special.Ledger._check_new
        def concurrent(self, event):
            verify(self,event)
            self.path.parent.mkdir(parents=True,exist_ok=True)
            self.path.write_bytes(b'elsewhere')
        with patch.object(special.Ledger,'_check_new',concurrent),self.assertRaisesRegex(ValueError,'已变化'):
            special.save(*self.args,expect=b.head,config=self.config)
        self.assertEqual(b.path.read_bytes(),b'elsewhere')
