from pathlib import Path
import tempfile
import unittest

from muxia import delivery, project, stages, storage, work_items


class CollaborativeHandoff(unittest.TestCase):
    def test_later_work_checks_indirect_review_and_current_hand_in(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)/'短片'
            project.init_project(root)
            ep = 'EP01'
            project.add_episode(root,ep)
            run = stages.open_stage(root,'02',ep)['run_id']
            stages.answer_stage(root,run,'human','我写稿',ep)
            def item(action,key,**options):
                return work_items.update(root,ep,run,action,key,'human',**options)
            for key,after in [('A',[]),('B',['A']),('C',['B']),('D',[])]:
                item('assign',key,description=key,after=after)
                (root/key).write_text(key)
            item('finish','A',artifact='A')
            item('finish','B',artifact='B')
            stages.review_artifact(root,ep,run,'A','原话','human','revise','核对原话')
            item('finish','D',artifact='D')
            with self.assertRaisesRegex(ValueError,'返工'):
                item('start','C')
            stages.review_artifact(root,ep,run,'A','原话','human','approve','核对通过')
            item('start','C')
            (root/'A').write_text('新版')
            self.assertEqual([p['task'] for p in project.check_project(root)['pending']],['A'])
            with self.assertRaisesRegex(ValueError,'已变更'):
                item('finish','C',artifact='C')
            (root/'A').write_text('A')
            self.assertFalse(project.check_project(root).get('pending'))
            item('finish','C',artifact='C')
            (root/'B').write_text('另一个版本')
            with self.assertRaisesRegex(ValueError,'已变更'):
                stages.finish_stage(root,run,'C',ep,'human')
            (root/'B').write_text('B')
            stages.finish_stage(root,run,'C',ep,'human')

    def test_scope_change_reopens_question_and_preserves_review_history(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()/'测试'
            project.init_project(root)
            ep = 'EP01'
            project.add_episode(root,ep)
            run = stages.open_stage(root,'07',ep)['run_id']
            stages.answer_stage(root,run,'ai','这次只核对对白',ep)
            path = f'分集/{ep}/对白.md'
            (root/path).write_text('待确认的词')
            stages.review_artifact(root,ep,run,path,'对白','ai','pending','专名需要确认')
            with self.assertRaisesRegex(ValueError,'待核'):
                stages.finish_stage(root,run,path,ep,'ai')
            new = stages.rescope(root,run,ep,'全片终审','改为审全片')
            self.assertEqual(new['status'],'待答')
            self.assertIsNone(new['final_decider'])
            self.assertEqual(stages.rescope(root,run,ep,'全片终审','改为审全片'),new)
            with self.assertRaisesRegex(ValueError,'续作'):
                stages.resume_stage(root,run,ep)
            self.assertEqual(project.open_record(root,ep)['stage_runs'][0]['assessments'][0]['verdict'],'pending')

    def test_separate_contributions_and_unpublished_retrospective(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()/'第一集'
            project.init_project(root)
            ep = 'EP01'
            project.add_episode(root,ep)
            run = stages.open_stage(root,'02',ep)['run_id']
            def item(action,key,owner,**kwargs):
                return work_items.update(root,ep,run,action,key,owner,**kwargs)
            with self.assertRaisesRegex(ValueError,'答复'):
                item('assign','D','human',description='对白')
            stages.answer_stage(root,run,'collaborative','我写对白，你写旁白，我定稿',ep,
                                '对白','旁白','human','两份交回后合并')
            item('assign','D','human',description='对白')
            item('assign','N','ai',description='旁白')
            item('assign','M','human',description='合并稿',after=['D','N'])
            with self.assertRaisesRegex(ValueError,'依赖'):
                item('start','M','human')
            def handin(key,owner):
                file = f'分集/{ep}/{key}.md'
                (root/file).write_text(f'{key} 的内容')
                item('finish',key,owner,artifact=file)
                return file
            handin('N','ai')
            with self.assertRaisesRegex(ValueError,'尚未交回'):
                stages.finish_stage(root,run,f'分集/{ep}/N.md',ep,'human')
            handin('D','human')
            item('start','M','human')
            final = handin('M','human')
            stages.finish_stage(root,run,final,ep,'human')
            last = stages.open_stage(root,'09',ep)['run_id']
            stages.answer_stage(root,last,'human','这次只复盘创作成本',ep)
            def submit():
                return delivery.retrospect(root,ep,last,None,'现场制作笔记','配音用了两次','下次先排练',
                             'human',basis_run=run,hypothesis='停顿还可以调整',lesson='拍前先读一句',
                             costs=[{'item':'配音','amount':2,'unit':'次','source':'现场制作笔记'}])
            event = submit()
            self.assertEqual(event,submit())
            self.assertEqual(len(storage.read_yaml(root/'系列设定/系列设定.yaml')['lessons']),1)
            self.assertEqual(delivery.check(root,ep),[])
