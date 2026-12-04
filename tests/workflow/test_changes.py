from pathlib import Path
import tempfile
import unittest

from muxia import changes, creative, project, stages


class CompareWorkOrders(unittest.TestCase):
    def test_current_and_saved_diffs_are_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()/'作品'
            project.init_project(root)
            project.add_episode(root,'EP01')
            run = stages.open_stage(root,'04','EP01')['run_id']
            stages.answer_stage(root,run,'ai','本轮由 AI 定稿','EP01')
            path = root/'分集/EP01/提示词/创作任务.yaml'
            path.parent.mkdir()
            task = {'id':'I1','kind':'image','brief':'晨光','target':{'mode':'generic'},'parameters':{'seed':2}}
            path.write_bytes(project._record_bytes({'tasks':[task]}))
            first = creative.export_sheet(root,'EP01',run,'I1')
            creative.adopt(root,'EP01',run,'I1',first['sha256'],'ai')
            self.assertEqual(changes.compare(root,'EP01','image','I1')['diff'],'')
            task.update(brief='暮色',parameters={'seed':4})
            path.write_bytes(project._record_bytes({'tasks':[task]}))
            snapshot = {p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
            diff = changes.compare(root,'EP01','image','I1')
            self.assertTrue(diff['source_changed'])
            for line in ('-晨光','+暮色','"seed": 2','"seed": 4'):
                self.assertIn(line,diff['diff'])
            self.assertEqual(snapshot,{p:p.read_bytes() for p in root.rglob('*') if p.is_file()})
            other = creative.export_sheet(root,'EP01',run,'I1')
            self.assertIn('+暮色',changes.compare(root,'EP01','image','I1',after=other['sha256'])['diff'])

    def test_voice_diff_shows_unverified_replacement_only_in_comparison(self):
        from muxia import prompts, views
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()/'作品'
            project.init_project(root)
            project.add_episode(root,'EP01')
            run = stages.open_stage(root,'04','EP01')['run_id']
            stages.answer_stage(root,run,'ai','只对比文字','EP01')
            folder = root/'分集/EP01'
            (folder/'剧本.fountain').write_text('[[line:L1]]\n@兰\n等我。\n',encoding='utf-8')
            path = folder/'提示词/语音任务.yaml'
            path.parent.mkdir()
            target = dict(mode='platform',platform='Grok',entry='https://api.x.ai/v1/tts',
                          prepared_text='<soft>等我。</soft>',verified_against='虚构核对依据')
            task = dict(id='A1',lines=[{'line':'L1'}],target=target)
            def save():
                path.write_bytes(project._record_bytes({'tasks':[task]}))
                return prompts.load_voice(root,'EP01')['A1']
            target['basis_sha256'] = save()['basis_sha256']
            save()
            first = views.export_sheet(root,run,'voice','EP01',task_id='A1')
            stages.adopt_voice(root,'EP01',run,'A1',first['sha256'],'ai')
            target['prepared_text'] = '<whisper>等我。</whisper>'
            draft = save()
            self.assertFalse(draft['ready'])
            self.assertNotIn(target['prepared_text'],prompts.render_voice(draft))
            diff = changes.compare(root,'EP01','voice','A1')['diff']
            self.assertIn('-<soft>等我。</soft>',diff)
            self.assertIn('+<whisper>等我。</whisper>',diff)
