"""使用虚构字节与固定探测报告验证现场登记、审查、选段和重试。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from muxia import asset_review, field_notes, media, project, record_pack, stages, storage, takes, views


class AssetReviewAndTakes(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / '站房'
        self.ep = 'EP01'
        project.init_project(self.root)
        project.add_episode(self.root, self.ep)
        self.dir = self.root / '分集/EP01'
        (self.dir / '分镜.yaml').write_text('shots: [{id: S1, scene: 站台, picture: {method: capture, intent: 等车}}]\n')
        (self.dir / '素材').mkdir()
        self.runs = {}
        for phase in ('04', '05', '06'):
            run = stages.open_stage(self.root, phase, self.ep)['run_id']
            self.runs[phase] = run
            stages.answer_stage(self.root, run, 'human', '我负责本轮核对。', self.ep)
        self.sheet = views.export_sheet(self.root, self.runs['04'], 'shooting', self.ep)['path']
        self.assets = {}
        for identifier, ver, streams in [('C', 'v1', ['video','audio']), ('C','v2',['video','audio']), ('MIC','v1',['audio'])]:
            file = self.dir / '素材' / (identifier + ver + '.fixture')
            file.write_bytes((identifier+ver).encode())
            report = {'duration_ms':1000, 'streams':streams, 'streams_ms':{s:1000 for s in streams}}
            with patch.object(media, '_probe', return_value=report):
                self.assets[identifier,ver] = media.register(self.root, self.ep, self.runs['05'], identifier, ver,
                    file.relative_to(self.root).as_posix(), 'capture', shot='S1')

    def review(self, rid, stream, verdict, start=None, end=None, version='v1', **kwargs):
        return asset_review.review(self.root, self.ep, self.runs['05'], rid, 'C', version, stream,
            self.assets['C',version]['sha256'], 'human', 'human', verdict, '回放记录 '+rid,
            start=start, end=end, **kwargs)

    def take(self, tid='T01', **options):
        return takes.add(self.root,self.ep,self.runs['05'],'human',self.sheet,tid,'S1','镜次二',
                         'picture','C','v1',self.assets['C','v1']['sha256'],100,500,'场记原话',**options)

    def test_reviews_are_version_stream_and_interval_specific(self):
        self.review('P1','video','usable')
        self.review('A1','audio','usable')
        self.review('A2','audio','retake',200,500,follow_up='补录这一段破音')
        self.review('A3','audio','usable',300,400)
        media.select(self.root,self.ep,self.runs['06'],'picture','S1','C','v1','human')
        media.select(self.root,self.ep,self.runs['06'],'sound','S1','C','v1','human',start=300,end=400)
        with self.assertRaisesRegex(ValueError, 'retake'):
            media.select(self.root,self.ep,self.runs['06'],'sound','S1','C','v1','human',start=190,end=301)
        with self.assertRaisesRegex(ValueError, 'pending'):
            media.select(self.root,self.ep,self.runs['06'],'picture','S1','C','v2','human')
        pending = media.check(self.root,self.ep)
        self.assertEqual([(p['source_in_ms'],p['source_out_ms']) for p in pending if p.get('review_id')=='A2'],
                         [(200,300),(400,500)])
        row=dict(id='P',asset='C',version='v1',stream='audio',track='A',timeline_ms=0,source_in_ms=220,source_out_ms=280)
        ledger=media._ledger(self.root,self.ep); assets,choices=media._indexes(self.root,self.ep,ledger)
        self.assertEqual(media.validate_edit({'timebase':'ms','placements':[row]},assets,choices,
                         root=self.root,episode=self.ep),['P'])
        same=self.review('A3','audio','usable',300,400)
        self.assertEqual(same['id'],'A3')
        with self.assertRaises(ValueError):
            self.review('A3','audio','reject',300,400)
        with self.assertRaises(ValueError):
            asset_review.review(self.root,self.ep,self.runs['05'],'X','C','v1','audio',
                self.assets['C','v1']['sha256'],'ai','human','usable','未经约定')

    def test_new_round_can_resume_take_before_index_write(self):
        self.take()
        write = storage.atomic_write
        def interrupt(path, raw):
            if path.name == '素材索引.yaml':
                raise OSError('模拟索引落盘前中断')
            write(path,raw)
        with patch.object(storage,'atomic_write',side_effect=interrupt), self.assertRaises(OSError):
            takes.apply(self.root,self.ep,'T01',self.runs['06'],'human')
        self.assertTrue(any(p.get('task') == 'T01' for p in project.check_project(self.root)['pending']))
        stages.finish_stage(self.root,self.runs['06'],'分集/EP01/素材索引.yaml',self.ep,'human')
        new = stages.open_stage(self.root,'06',self.ep,new_round=True)['run_id']
        stages.answer_stage(self.root,new,'human','我重新核对这一条',self.ep)
        with self.assertRaises(ValueError):
            takes.apply(self.root,self.ep,'T01',new,'ai')
        result = takes.apply(self.root,self.ep,'T01',new,'human')
        self.assertEqual(result['merge']['run_id'],new)
        self.assertEqual(result['status'],'applied')
        record_pack.pack_project(self.root)

    def test_take_merge_keeps_original_and_recovers_after_index_write(self):
        sync=dict(asset='MIC',version='v1',sha256=self.assets['MIC','v1']['sha256'],offset_ms=30)
        self.take(sync=sync)
        source=self.dir/'素材索引.yaml'; before=source.read_bytes()
        save=field_notes._save
        def fail_after_ledger(root, episode, data):
            if data['takes'][0]['status']=='applied':
                raise OSError('模拟最后保存失败')
            return save(root,episode,data)
        with patch.object(field_notes,'_save',side_effect=fail_after_ledger), self.assertRaises(OSError):
            takes.apply(self.root,self.ep,'T01',self.runs['06'],'human')
        old=next((self.dir/'现场批注原稿').glob('素材索引-*.yaml'))
        self.assertEqual(old.read_bytes(),before)
        with self.assertRaisesRegex(ValueError,'正在写入'):
            record_pack.pack_project(self.root)
        merged=takes.apply(self.root,self.ep,'T01',self.runs['06'],'human')
        self.assertEqual(merged,takes.apply(self.root,self.ep,'T01',self.runs['06'],'human'))
        ledger=storage.read_yaml(source)
        self.assertEqual(len(ledger['selection_history']),1)
        self.assertEqual(ledger['selections'][0]['sync'],sync)
        self.assertEqual(merged['comment'],'场记原话')
        receipt=record_pack.pack_project(self.root); dest=self.root.parent/'接手'
        record_pack.restore_project(dest,self.root/receipt['path'])
        self.assertEqual(field_notes.list_notes(dest,self.ep)['takes'],[merged])
        self.assertFalse((dest/'分集/EP01/素材').exists())

    def test_sheet_before_new_selection_keeps_take_as_conflicting_suggestion(self):
        media.select(self.root,self.ep,self.runs['06'],'picture','S1','C','v2','human')
        self.take()
        with self.assertRaisesRegex(ValueError,'另行改动'):
            takes.apply(self.root,self.ep,'T01',self.runs['06'],'human')
        self.assertEqual(media._ledger(self.root,self.ep)['selections'][0]['version'],'v2')
        self.assertEqual(field_notes.list_notes(self.root,self.ep)['takes'][0]['status'],'pending')

    def test_retake_resolution_preserves_original_rejection(self):
        self.review('bad','audio','retake',100,600,follow_up='补录。')
        self.review('good','audio','usable',0,500,version='v2',resolves='bad')
        self.assertFalse(any(x.get('review_id')=='bad' for x in media.check(self.root,self.ep)))
        with self.assertRaisesRegex(ValueError,'retake'):
            media.select(self.root,self.ep,self.runs['06'],'sound','S1','C','v1','human',start=100,end=600)
        media.select(self.root,self.ep,self.runs['06'],'sound','S1','C','v2','human',start=0,end=500)
        self.review('worse','audio','reject',20,30,version='v2')
        self.assertTrue(any(x.get('review_id')=='bad' for x in media.check(self.root,self.ep)))

    def test_composite_layers_and_non_drop_timecodes(self):
        media.select(self.root,self.ep,self.runs['06'],'picture','S1','C','v1','human')
        def save_composite(key, layers):
            path=self.dir/'素材'/f'{key}.fixture';path.write_bytes(key.encode())
            report={'streams':['video'],'streams_ms':{'video':2000},'duration_ms':2000}
            with patch.object(media,'_probe',return_value=report):
                return media.register(self.root,self.ep,self.runs['05'],key,'v1',path.relative_to(self.root).as_posix(),
                                      'composite',layers=layers)
        composite=save_composite('comp',[dict(name='底板',asset='C',version='v1',selection='picture',object='S1')])
        self.assertEqual(composite['layers'][0]['sha256'],self.assets['C','v1']['sha256'])
        save_composite('final',[dict(name='上游画面',asset='comp',version='v1')])
        draw={'id':'P','asset':'final','version':'v1','stream':'video','track':'V','timeline_ms':2000,
              'source_in_ms':40,'source_out_ms':1240}
        edit_path=self.dir/'剪辑.yaml'
        edit_path.write_bytes(project._record_bytes({'timebase':'ms','placements':[draw]}))
        ticket=media.handoff(self.root,self.ep,self.runs['06'],fps=25)
        sheet=storage.read_yaml(self.root/ticket['path'])
        self.assertEqual(sheet['timecodes']['placements'][0],dict(id='P',source_in='00:00:00:01',
                         source_out='00:00:01:06',timeline_start='00:00:02:00'))
        media.select(self.root,self.ep,self.runs['06'],'picture','S1','C','v2','human')
        self.assertEqual({r['task'] for r in media.check(self.root,self.ep)},{'comp','final','P'})
        with self.assertRaisesRegex(ValueError,'待核'):
            media.select(self.root,self.ep,self.runs['06'],'picture','S1','final','v1','human')
        self.assertEqual(storage.read_yaml(edit_path)['placements'],[draw])
        with self.assertRaises(ValueError):
            save_composite('bad',[dict(name='错误',asset='C',version='v1',sha256='0'*64)])

    def test_v4_signed_subtitles_review_and_portable_legacy_without_files(self):
        import json
        import zipfile
        from muxia import subtitles
        (self.dir/'剧本.fountain').write_text('[[line:L1]]\n@旁白\n等车。\n',encoding='utf-8')
        subtitles.set_cue(self.root,self.ep,self.runs['06'],'sub1','L1',100,300,'human')
        subtitle=subtitles.export(self.root,self.ep,self.runs['06'],'srt')
        run=stages.open_stage(self.root,'07',self.ep)['run_id']
        stages.answer_stage(self.root,run,'human','我审字幕。',self.ep)
        stages.finish_stage(self.root,run,subtitle['path'],self.ep,'human')
        legacy=self.dir/'旧版制作资料.yaml'
        legacy.write_bytes(project._record_bytes({'schema_version':1,'format':'live','scope':self.ep,'documents':[]}))
        (self.root/'导入清单.yaml').write_bytes(b'source: private-root')
        self.review('only','video','usable')
        receipt=record_pack.pack_project(self.root); archive=self.root/receipt['path']
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(json.loads(z.read('交接清单.json'))['version'],4)
            self.assertNotIn('导入清单.yaml',z.namelist())
        dest=self.root.parent/'副本'
        self.assertTrue(record_pack.restore_project(dest,archive)['valid'])
        self.assertEqual((dest/subtitle['path']).read_bytes(),(self.root/subtitle['path']).read_bytes())
        self.assertEqual((dest/legacy.relative_to(self.root)).read_bytes(),legacy.read_bytes())

    def test_stale_prompt_sources_block_only_affected_direct_and_composite_placements(self):
        from muxia import creative, prompts
        prompt_dir=self.dir/'提示词';prompt_dir.mkdir()
        cards=self.root/'系列设定/系列设定.yaml';cards.parent.mkdir()
        facts={'characters':{},'world':{},'facts':{'F1':{'claim':'站房有两扇门','source':'档案 A','verification':'verified'}}}
        cards.write_bytes(project._record_bytes(facts))
        art=prompt_dir/'创作任务.yaml'
        arts={'tasks':[{'id':'I1','kind':'image','brief':'清晨站台','series_refs':[{'group':'facts','id':'F1'}],'target':{'mode':'generic'}},
                       {'id':'I2','kind':'image','brief':'旧钥匙','target':{'mode':'generic'}}]}
        art.write_bytes(project._record_bytes(arts))
        text=self.dir/'剧本.fountain'
        text.write_text('[[line:L1]]\n@旅客\n第一句。\n\n[[line:L2]]\n@旅客\n第二句。\n')
        (prompt_dir/'语音任务.yaml').write_text('tasks: [{id: V1, lines: [{line: L1}, {line: L2}], target: {mode: generic}}]\n')
        folded=views.export_sheet(self.root,self.runs['04'],'voice',self.ep,task_id='V1')
        stages.adopt_voice(self.root,self.ep,self.runs['04'],'V1',folded['sha256'],'human')
        def register(key,stream,origin=None,layers=None):
            path=self.dir/'素材'/f'{key}.fixture';path.write_bytes(key.encode())
            result={'streams':[stream]}
            if stream!='image':result.update(duration_ms=300,streams_ms={stream:300})
            with patch.object(media,'_probe',return_value=result):
                return media.register(self.root,self.ep,self.runs['05'],key,'v1',path.relative_to(self.root).as_posix(),
                                      'composite' if layers else 'generated',origin=origin,layers=layers)
        for name in ('I1','I2'):
            sheet=creative.export_sheet(self.root,self.ep,self.runs['04'],name)
            creative.adopt(self.root,self.ep,self.runs['04'],name,sheet['sha256'],'human')
            register(name,'image',{'kind':'image','task':name,'sha256':sheet['sha256']})
        for lid in ('L1','L2'):
            origin=prompts.voice_origin(self.root,self.ep,'V1',lid,folded['sha256'])
            register(lid,'audio',origin)
        register('MIX','video',layers=[{'name':'底片','asset':'I1','version':'v1'}])
        placements=[dict(id=id,asset=id,version='v1',stream=stream,track=id,source_in_ms=0,source_out_ms=100,timeline_ms=0)
                    for id,stream in [('I1','image'),('I2','image'),('MIX','video'),('L1','audio'),('L2','audio')]]
        edit={'timebase':'ms','placements':placements}
        assets,selected=media._indexes(self.root,self.ep,media._ledger(self.root,self.ep))
        def stale():
            return set(media.validate_edit(edit,assets,selected,root=self.root,episode=self.ep))
        self.assertEqual(stale(),set())
        facts['facts']['F1']['claim']='站房改为三扇门';cards.write_bytes(project._record_bytes(facts))
        text.write_text(text.read_text().replace('第二句。','改第二句。'))
        self.assertEqual(stale(),{'I1','MIX','L2'})
        edit['placements']=[p for p in placements if p['id'] in ('I2','L1')]
        self.assertEqual(stale(),set())

    def test_bound_external_sync_is_checked_at_the_placement_times(self):
        sync=dict(asset='MIC', version='v1', sha256=self.assets['MIC','v1']['sha256'], offset_ms=30)
        self.take(sync=sync)
        takes.apply(self.root,self.ep,'T01',self.runs['06'],'human')
        assets,choices=media._indexes(self.root,self.ep,media._ledger(self.root,self.ep))
        picture=dict(id='P',asset='C',version='v1',source_in_ms=100,source_out_ms=300,timeline_ms=500,
                     track='V',stream='video',selection='picture',object='S1')
        sound=dict(id='A',asset='MIC',version='v1',source_in_ms=130,source_out_ms=330,timeline_ms=500,
                   track='A',stream='audio',sync_to='P')
        edit={'timebase':'ms','placements':[picture,sound]}
        self.assertEqual(media.validate_edit(edit,assets,choices,root=self.root,episode=self.ep),[])
        sound['timeline_ms']+=10
        self.assertEqual(media.validate_edit(edit,assets,choices,root=self.root,episode=self.ep),['A'])

    def test_v4_snapshot_referenced_only_by_work_or_approval_and_private_exclusion(self):
        import json
        import zipfile
        from muxia import work_items
        text='1\n00:00:02,000 --> 00:00:02,900\n回家。\n'.encode()
        digest=field_notes._sha(text)
        rel=f'分集/EP01/工作单/字幕/字幕-{digest}.srt'
        sheet=self.root/rel;sheet.parent.mkdir(parents=True);sheet.write_bytes(text)
        run=self.runs['04']
        work_items.update(self.root,self.ep,run,'assign','W','human',description='交回这版字幕')
        work_items.update(self.root,self.ep,run,'start','W','human')
        work_items.update(self.root,self.ep,run,'finish','W','human',artifact=rel)
        publish=self.dir/'发布委托.yaml'
        publish.write_bytes(project._record_bytes({'schema_version':1,'project_id':project.open_record(self.root)['project_id'],
                                                  'episode':self.ep,'requests':[]}))
        local=self.root/'private/youtube/session.json';local.parent.mkdir(parents=True);local.write_bytes(b'EXCLUDED-SESSION')
        receipt=record_pack.pack_project(self.root);archive=self.root/receipt['path']
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(z.read(rel),text)
            self.assertEqual(json.loads(z.read('交接清单.json'))['version'],4)
            self.assertNotIn('private/youtube/session.json',z.namelist())
            self.assertNotIn(b'EXCLUDED-SESSION',b''.join(z.read(n) for n in z.namelist()))
        checks=[row for row in receipt['artifact_checks'] if row.get('work_item')=='W']
        self.assertEqual([row['status'] for row in checks],['matched'])
        dest=self.root.parent/'其他设备'
        self.assertTrue(record_pack.restore_project(dest,archive)['valid'])
        self.assertEqual((dest/rel).read_bytes(),text)
        self.assertEqual((dest/'分集/EP01/发布委托.yaml').read_bytes(),publish.read_bytes())
