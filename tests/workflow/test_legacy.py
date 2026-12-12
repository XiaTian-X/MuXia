"""从发布过的两套母本构造旧作品，以实际结构核对迁移和三方重导。"""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from muxia import legacy, project, storage


class LegacyImport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.dest = self.work/'新项目'

    def ai(self):
        source = self.work/'老项目'
        ep = source/'02_执行/第01集'
        ep.mkdir(parents=True)
        # 与 v1 初始化器生成的状态、镜头、中央剧本及成片记录一致。
        board = {'shots':[{'id':'镜头07','scene':'SC03','camera':'推','duration_s':4,
                           'description_zh':'站长把钥匙放在桌上。','generation':{'method':'图生视频'}}]}
        self.write(ep/'分镜.yaml',board)
        self.write(ep/'状态.yaml',{'episode':{'id':'第01集'},'shots':[
            {'id':'镜头07','video':{'file':'场景三候选.mp4'},'adopt':'资产/镜头视频/采用_v2.mp4'}]})
        self.write(ep/'成片/成片记录.yaml',{'episode':'第01集','latest_version':'v1','versions':[
            {'version':'v1','file':'成片/初剪.mp4'},{'version':'v2','file':'成片/备选.mp4'}]})
        self.write(ep/'任务.yaml',{'batches':[{'tasks':[{'type':'旁白','shot':'镜头07','target':'资产/音频/一期.wav'}]}]})
        for rel in ('资产/镜头视频/场景三候选.mp4','成片/初剪.mp4','成片/备选.mp4','资产/音频/一期.wav'):
            file=ep/rel;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(b'sample')
        script=source/'01_内容/剧本/第01集.fountain';script.parent.mkdir(parents=True)
        script.write_bytes('Title: 旧站房\r\n\r\n@兰\r\n还在。\r\n'.encode('utf-8-sig'))
        return source, ep, script, board

    @staticmethod
    def write(path,obj):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(yaml.safe_dump(obj,allow_unicode=True,sort_keys=False),encoding='utf-8')

    def test_confirmed_transfers_preserve_source_versions_and_require_current_basis(self):
        from muxia import legacy_transfer as transfer, media, record_pack, stages
        source, ep, script, board = self.ai()
        legacy.apply_migration(source,self.dest)
        items = transfer.catalog(self.dest,'EP01')['items']
        video = next(row for row in items if row['source'].endswith('场景三候选.mp4'))
        first = next(row for row in items if row['kind'] == 'movie' and row['was_latest'])
        def start(phase):
            rid = stages.open_stage(self.dest,phase,'EP01')['run_id']
            stages.answer_stage(self.dest,rid,'human','我核对旧作品', 'EP01')
            return rid
        five = start('05')
        def step(run,spec,**kw):
            return transfer.transfer(self.dest,'EP01',run,'human',spec,**kw)
        def confirm(run,spec,**kw):
            preview = step(run,spec,**kw)
            result = step(run,spec,apply=preview['preview_sha256'],**kw)
            self.assertEqual(result['state'],'applied')
            self.assertEqual(step(run,spec,apply=preview['preview_sha256'],**kw)['state'],'already_applied')
            return result
        spec = {'action':'register','item':video['id'],'asset':'V1','version':'v1','source':'generated'}
        preview = step(five,spec,source_root=source)
        self.assertFalse((self.dest/preview['path']).exists())
        (source/video['source']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'重新预览'):
            step(five,spec,source_root=source,apply=preview['preview_sha256'])
        report = {'streams':['video'],'duration_ms':5000,'streams_ms':{'video':5000}}
        with patch.object(media,'_probe',return_value=report):
            result = confirm(five,spec,source_root=source)
        self.assertEqual((self.dest/result['path']).read_bytes(),b'changed')
        six = start('06')
        pick = {'action':'select','item':video['id'],'asset':'V1','version':'v1','role':'picture','object':'SH07'}
        with self.assertRaisesRegex(ValueError,'入出点'):
            step(six,pick)
        confirm(six,{**pick,'source_in_ms':500,'source_out_ms':1500})
        layers = [{'name':'底片','asset':'V1','version':'v1','selection':'picture','object':'SH07'}]
        composite = {**spec,'asset':'MIX','source':'composite','layers':layers}
        ready = step(five,composite,source_root=source)
        self.assertEqual(ready['layers'][0]['source_in_ms'],500)
        confirm(six,{**pick,'source_in_ms':200,'source_out_ms':1600})
        with self.assertRaisesRegex(ValueError,'重新预览'):
            step(five,composite,source_root=source,apply=ready['preview_sha256'])
        confirm(six,{**pick,'source_in_ms':500,'source_out_ms':1500})
        with patch.object(media,'_probe',return_value=report):
            confirm(five,composite,source_root=source)
        with self.assertRaisesRegex(ValueError,'不同内容或来源'):
            step(five,{**composite,'layers':[{**layers[0],'name':'另一层'}]},source_root=source)
        slot = {'action':'place','item':video['id'],'role':'picture','object':'SH07','id':'P1','track':'V','timeline_ms':200}
        file = self.dest/'分集/EP01/剪辑.yaml'
        file.write_text('timebase: ms\nplacements: []\n',encoding='utf-8')
        previous = step(six,slot)['preview_sha256']
        original = file.read_bytes() + '# 剪辑师的备注\n'.encode()
        file.write_bytes(original)
        with self.assertRaisesRegex(ValueError,'重新预览'):
            step(six,slot,apply=previous)
        self.assertEqual(file.read_bytes(),original)
        confirm(six,slot)
        backup = file.parent/'剪辑原稿'/(hashlib.sha256(original).hexdigest()+'.yaml')
        self.assertEqual(backup.read_bytes(),original)
        self.assertEqual(media._edit(self.dest,'EP01')['placements'][0]['source_in_ms'],500)
        with self.assertRaisesRegex(ValueError,'手工改动'):
            step(six,{**slot,'timeline_ms':500})
        seven = start('07')
        candidate = confirm(seven,{'action':'candidate','item':first['id']},source_root=source)
        self.assertEqual(storage.read_yaml(self.dest/candidate['record'])['status'],'待本版终审')
        self.assertFalse((self.dest/'分集/EP01/交付登记.yaml').exists())
        archive = record_pack.pack_project(self.dest)
        copy = self.work/'恢复'
        record_pack.restore_project(copy,self.dest/archive['path'])
        self.assertEqual(media._ledger(copy,'EP01'),media._ledger(self.dest,'EP01'))

    def test_reimport_keeps_exact_hand_ins_and_still_updates_unrelated_board(self):
        from muxia import stages, work_items
        source, folder, script, board = self.ai()
        legacy.apply_migration(source,self.dest)
        run = stages.open_stage(self.dest,'02','EP01')['run_id']
        stages.answer_stage(self.dest,run,'human','按原稿交回','EP01')
        name = '分集/EP01/剧本.fountain'
        work_items.update(self.dest,'EP01',run,'assign','A','human',description='原稿')
        work_items.update(self.dest,'EP01',run,'finish','A','human',artifact=name)
        original = script.read_bytes()
        script.write_text('另一个版本',encoding='utf-8')
        board['shots'][0]['description_zh'] = '站长走向窗边。'
        self.write(folder/'分镜.yaml',board)
        preview = legacy.plan_migration(source,self.dest,show_diff=True)
        row = next(c for c in preview['changes'] if c['target'] == name)
        self.assertEqual(row['action'],'conflict')
        self.assertIn('另一个版本',row['diff'])
        self.assertEqual(legacy.apply_migration(source,self.dest)['state'],'conflicts')
        self.assertEqual((self.dest/name).read_bytes(),original)
        self.assertIn('走向窗边',(self.dest/'分集/EP01/分镜.yaml').read_text(encoding='utf-8'))
        stages.finish_stage(self.dest,run,name,'EP01','human')
        self.assertEqual(legacy.apply_migration(source,self.dest)['state'],'conflicts')
        self.assertEqual((self.dest/name).read_bytes(),original)

    def test_reimport_preserves_script_when_external_line_ids_would_break(self):
        from muxia import manuscript, stages
        source, _, script, _ = self.ai()
        legacy.apply_migration(source,self.dest)
        run = stages.open_stage(self.dest,'02','EP01')['run_id']
        stages.answer_stage(self.dest,run,'human','保留人稿并编号','EP01')
        raw = script.read_bytes()
        manuscript.bind(self.dest,'EP01',run,'human',hashlib.sha256(raw).hexdigest(),{'L1':3})
        script.write_bytes(raw.replace('还在'.encode(),'走了'.encode()))
        preview = legacy.plan_migration(source,self.dest,show_diff=True)
        row = next(c for c in preview['changes'] if c['target'].endswith('剧本.fountain'))
        self.assertEqual(row['action'],'conflict')
        self.assertIn('走了',row['diff'])
        self.assertEqual(legacy.apply_migration(source,self.dest)['state'],'conflicts')
        self.assertEqual((self.dest/row['target']).read_bytes(),raw)
        project.check_project(self.dest)
        manuscript.bind(self.dest,'EP01',run,'human',hashlib.sha256(raw).hexdigest(),{})
        self.assertEqual(legacy.apply_migration(source,self.dest)['state'],'updated')
        self.assertEqual((self.dest/row['target']).read_bytes(),script.read_bytes())

    def test_recheck_old_mapping_retry_after_bad_media_and_validate_provenance(self):
        from muxia import legacy_transfer, media, stages
        source, folder, _, _ = self.ai()
        legacy.apply_migration(source,self.dest)
        row = next(r for r in legacy_transfer.catalog(self.dest,'EP01')['items']
                   if r['source'].endswith('场景三候选.mp4'))
        run = stages.open_stage(self.dest,'05','EP01')['run_id']
        stages.answer_stage(self.dest,run,'human','核对后转入','EP01')
        mapping = dict(action='register',item=row['id'],source='generated',asset='A',version='v1')
        def transfer(**kw):
            return legacy_transfer.transfer(self.dest,'EP01',run,'human',mapping,source_root=source,**kw)
        preview = transfer()
        status = folder/'状态.yaml'
        old = status.read_bytes()
        status.write_bytes(old.replace('场景三候选'.encode(), '另一个镜头'.encode()))
        with self.assertRaisesRegex(ValueError,'映射已改变'):
            transfer(apply=preview['preview_sha256'])
        self.assertFalse((self.dest/preview['path']).exists())
        status.write_bytes(old)
        with patch.object(media,'_probe',side_effect=ValueError('模拟原片损坏')):
            with self.assertRaisesRegex(ValueError,'模拟原片损坏'):
                transfer(apply=preview['preview_sha256'])
        (source/row['source']).write_bytes(b'corrected')
        retry = transfer()
        with patch.object(media,'_probe',return_value={'streams':['video'],'duration_ms':1000,'streams_ms':{'video':1000}}):
            transfer(apply=retry['preview_sha256'])
        self.assertEqual((self.dest/preview['path']).read_bytes(), b'sample')
        self.assertEqual((self.dest/retry['path']).read_bytes(), b'corrected')
        project.check_project(self.dest)
        path = self.dest/'分集/EP01/素材索引.yaml'
        ledger = storage.read_yaml(path)
        link = ledger['assets'][0]['legacy']
        link['decided_by'] = 'ai'
        self.write(path,ledger)
        with self.assertRaisesRegex(ValueError,'定稿人'):
            project.check_project(self.dest)
        link.update(decided_by='human',source='另一条.mp4')
        self.write(path,ledger)
        with self.assertRaisesRegex(ValueError,'来源位置'):
            project.check_project(self.dest)
        link.update(source=row['source'],item='a'*64)
        self.write(path,ledger)
        self.assertTrue(any(p.get('task') == link['item'] for p in project.check_project(self.dest)['pending']))

    def test_live_timing_and_external_audio_can_be_reused(self):
        from muxia import legacy_transfer as transfer, media, stages
        root = self.work/'旧实拍'
        folder = root/'03_分集/第01集'
        def write(name, text):
            path = folder/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(text,encoding='utf-8')
        write('分镜/场景-01.md','# 分镜 · 场景01\n- **场景编号**：SC01\n### 镜头 02\n'
              '**画面描述**：\n她轻轻推开门。\n\n**参考图**：\n（待填写）\n')
        write('素材/实拍/素材归档说明.md','| 文件名 | 机位 | 镜次 | 对应分镜 | 备注 |\n'
              '|---|---|---|---|---|\n| 门.mov | B | 3 | SC01-02 | 已采用 |\n')
        write('素材/实拍/门.mov','虚构画面')
        write('音频/现场录音/录音记录.md','## REC5\n- **同步偏移**：-120ms\n## REC6\n- **同步偏移**：200ms\n')
        write('剪辑/剪辑笔记.md','| 时间段 | 对应场景/镜头 | 源入点 | 源出点 |\n'
              '|---|---|---|---|\n| 00:02–00:05 | SC01-02 | 4秒 | 7秒 |\n'
              '| 00:05–00:08 | SC01-03 | 4秒 | 7秒 |\n')
        legacy.apply_migration(root,self.dest)
        rows = transfer.catalog(self.dest,'EP01')['items']
        video = next(r for r in rows if r['kind']=='asset')
        audio = next(r for r in rows if r.get('timing',{}).get('sync_offset_ms') == -120)
        timing = next(r for r in rows if r.get('timing',{}).get('timeline_ms') == 2000)
        shot = video['shot']
        def start(phase):
            rid = stages.open_stage(self.dest,phase,'EP01')['run_id']
            stages.answer_stage(self.dest,rid,'human','逐项确认旧资料','EP01')
            return rid
        def adopt(run,mapping,**kw):
            args = self.dest,'EP01',run,'human',mapping
            preview = transfer.transfer(*args,**kw)
            return transfer.transfer(*args,apply=preview['preview_sha256'],**kw)
        five = start('05')
        actual = self.dest/'分集/EP01/素材/录音.wav'
        actual.parent.mkdir(parents=True,exist_ok=True)
        actual.write_bytes(b'fictional')
        def probe(path):
            stream = 'audio' if path.suffix == '.wav' else 'video'
            return {'streams':[stream], 'duration_ms':8000, 'streams_ms':{stream:8000}}
        with patch.object(media,'_probe',side_effect=probe):
            v = adopt(five,dict(item=video['id'],action='register',source='capture',asset='V1',version='v1'),source_root=root)
            self.assertEqual(v['asset_record']['legacy']['take'],'3')
            adopt(five,dict(item=audio['id'],action='register',source='recording',asset='A1',version='v1',
                            path='分集/EP01/素材/录音.wav'))
        six = start('06')
        common = dict(item=video['id'],timing_item=timing['id'],role='picture',object=shot)
        other = next(r for r in rows if r.get('timing',{}).get('timeline_ms') == 5000)
        for wrong, reason in [(other,'不同镜号'), (audio,'没有可用于')]:
            with self.assertRaisesRegex(ValueError,reason):
                adopt(six,dict(common,action='select',asset='V1',version='v1',timing_item=wrong['id'],
                               source_in_ms=4000,source_out_ms=7000))
        wrong_audio = next(r for r in rows if r.get('timing',{}).get('sync_offset_ms') == 200)
        with self.assertRaisesRegex(ValueError,'不同录音'):
            adopt(six,dict(common,action='select',asset='V1',version='v1',sync_item=wrong_audio['id'],
                           sync_asset='A1',sync_version='v1'))
        entry = adopt(six,dict(common,action='select',asset='V1',version='v1',sync_item=audio['id'],
                               sync_asset='A1',sync_version='v1'))['selection']
        self.assertEqual(entry['sync']['offset_ms'],-120)
        slot = adopt(six,dict(common,action='place',track='V',id='P'))['placement']
        self.assertEqual((slot['source_in_ms'],slot['source_out_ms'],slot['timeline_ms']),(4000,7000,2000))
        project.check_project(self.dest)

    def test_readable_conflict_is_opt_in_and_does_not_write(self):
        source,ep,script,board = self.ai()
        legacy.apply_migration(source,self.dest)
        current = self.dest/'分集/EP01/剧本.fountain'
        current.write_text('我在车站。',encoding='utf-8')
        script.write_text('我在门前。',encoding='utf-8')
        def change(**kw):
            return next(c for c in legacy.plan_migration(source,self.dest,**kw)['changes']
                        if c['target'].endswith('剧本.fountain'))
        self.assertNotIn('diff',change())
        self.assertIn('-我在车站。',change(show_diff=True)['diff'])
        self.assertIn('+我在门前。',change(show_diff=True)['diff'])
        self.assertEqual(current.read_text(encoding='utf-8'),'我在车站。')

    def test_private_media_is_omitted_before_planning_and_other_records_still_move(self):
        from muxia import record_pack

        source, ep, _, _ = self.ai()
        marker = '虚构专用参考.mp4'
        state = storage.read_yaml(ep/'状态.yaml')
        state['shots'][0]['adopt'] = '资产\\私人资料\\' + marker
        self.write(ep/'状态.yaml',state)
        private = ep/'资产/私人资料'/marker
        private.parent.mkdir()
        private.write_bytes(b'fixture')

        plan = legacy.plan_migration(source,self.dest)
        self.assertFalse(self.dest.exists())
        episode = plan['episodes'][0]
        self.assertEqual((episode['shots'],episode['adopted']),(1,0))
        self.assertTrue(any('公开范围' in issue for issue in plan['issues']))
        self.assertNotIn(marker,str(plan))
        applied = legacy.apply_migration(source,self.dest)
        self.assertEqual(applied['episodes'],plan['episodes'])
        self.assertEqual(applied['issues'],plan['issues'])

        handoff = record_pack.pack_project(self.dest)
        restored = self.work/'换机'
        record_pack.restore_project(restored,self.dest/handoff['path'])
        folder = restored/'分集/EP01'
        board = storage.read_yaml(folder/'分镜.yaml')
        self.assertEqual(board['shots'][0]['id'],'SH07')
        index = storage.read_yaml(folder/'旧版素材索引.yaml')
        self.assertEqual(len(index['assets']),episode['assets'])
        self.assertTrue(any(row['source'].endswith('/场景三候选.mp4') for row in index['assets']))
        self.assertTrue(all(marker.encode() not in path.read_bytes() for path in restored.rglob('*.yaml')))
        self.assertEqual(private.read_bytes(),b'fixture')

    def test_ai_plan_adopt_and_safe_reimport(self):
        source,ep,script,board=self.ai()
        extra=source/'private/不交付.txt';extra.parent.mkdir();extra.write_text('敏感测试',encoding='utf-8')
        original = {p.relative_to(source):p.read_bytes() for p in source.rglob('*') if p.is_file()}
        preview=legacy.plan_migration(source,self.dest)
        self.assertFalse(self.dest.exists())
        self.assertEqual((preview['format'],preview['episodes'][0]['shots'],preview['episodes'][0]['adopted']),('ai',1,1))
        self.assertEqual(legacy.apply_migration(source,self.dest)['state'],'imported')
        self.assertEqual(original,{p.relative_to(source):p.read_bytes() for p in source.rglob('*') if p.is_file()})
        migrated=self.dest/'分集/EP01'
        self.assertEqual((migrated/'剧本.fountain').read_bytes(),script.read_bytes())
        self.assertEqual(project.check_project(self.dest)['episodes'],['EP01'])
        self.assertEqual(project.open_record(self.dest,'EP01')['stage_runs'],[])
        idx=storage.read_yaml(migrated/'旧版素材索引.yaml')
        chosen=[a for a in idx['assets'] if a['relation']=='adopt']
        self.assertEqual([(v['shot'],v['present']) for v in chosen],[('SH07',False)])
        self.assertEqual(idx['latest_version'],'v1')
        self.assertEqual(len(idx['versions']),2)
        self.assertFalse(any(p.suffix in ('.mp4','.wav','.txt') for p in self.dest.rglob('*')))
        self.assertEqual(legacy.apply_migration(source,self.dest)['state'],'unchanged')
        # 本地剧本改过，本轮只更新源分镜。随后双方都更改剧本，留待人工选择。
        local='作者已改的台词。'.encode()
        (migrated/'剧本.fountain').write_bytes(local)
        board['shots'][0]['description_zh']='把钥匙递给旅客。';self.write(ep/'分镜.yaml',board)
        updated=legacy.apply_migration(source,self.dest)
        self.assertEqual(updated['state'],'updated')
        self.assertIn('把钥匙递给旅客。',(migrated/'分镜.yaml').read_text())
        self.assertEqual((migrated/'剧本.fountain').read_bytes(),local)

        script.write_text('旧项目的新对白。',encoding='utf-8')
        conflicts=legacy.apply_migration(source,self.dest)
        conflict=next(c for c in conflicts['changes'] if c['action']=='conflict')
        self.assertEqual(conflict['source_sha256'],hashlib.sha256(script.read_bytes()).hexdigest())
        self.assertEqual(conflict['target_sha256'],hashlib.sha256(local).hexdigest())
        self.assertEqual((migrated/'剧本.fountain').read_bytes(),local)

    def test_moved_source_can_be_relinked_without_rewriting_a_local_script(self):
        source, _, script, _ = self.ai()
        legacy.apply_migration(source, self.dest)
        local = self.dest / '分集/EP01/剧本.fountain'
        local.write_bytes(b'local edit')
        relative = script.relative_to(source)
        moved = source.rename(self.work / '搬家的旧项目')
        with self.assertRaises(ValueError):
            legacy.plan_migration(moved, self.dest)
        self.assertEqual(legacy.relink_migration(moved, self.dest)['state'], 'linked')
        self.assertEqual(local.read_bytes(), b'local edit')
        (moved / relative).write_bytes(b'changed original')
        self.assertTrue(any(c['action'] == 'conflict' for c in legacy.plan_migration(moved, self.dest)['changes']))
        again = moved.rename(self.work / '来源不符')
        with self.assertRaisesRegex(ValueError, '基础不同'):
            legacy.relink_migration(again, self.dest)

    def test_live_materials_and_non_numeric_episodes(self):
        source=self.work/'实拍作品';ep=source/'03_分集/第12集'
        (ep/'分镜').mkdir(parents=True)
        (source/'03_分集/_集模板').mkdir()
        (source/'03_分集/未确认集号').mkdir()
        (ep/'剧本.fountain').write_bytes('一段锁定的原稿。'.encode('utf-8-sig'))
        (ep/'分镜/场景-01.md').write_text(
            '# 分镜 · 场景01\n- **场景编号**：SC01\n### 镜头 02\n- **机位**：窗边\n'
            '**画面描述**：\n她轻轻推开门。\n\n**参考图**：\n（待填写）\n',encoding='utf-8')
        t=ep/'素材/实拍/素材归档说明.md';t.parent.mkdir(parents=True)
        t.write_text('| 文件名 | 机位 | 镜次 | 对应分镜 | 质量 | 备注 |\n|---|---|---|---|---|---|\n'
                     '| 门口/第二条.mov | B | 2 | SC01-02 | OK | 已采用 |\n'
                     '| 第三条.mov | B | 3 | SC01-02 | OK | |\n',encoding='utf-8')
        (t.parent/'门口').mkdir();(t.parent/'门口/第二条.mov').write_bytes(b'video')
        final=ep/'成片/成片记录.md';final.parent.mkdir()
        final.write_text('| 版本 | 文件名 | 日期 | 修改内容 | 状态 |\n|---|---|---|---|---|\n'
                         '| v1 | 旧版.mp4 | 今天 | | 当前版本 |\n| v2 | 修改.mp4 | 今天 | | 备选 |',encoding='utf-8')
        result=legacy.apply_migration(source,self.dest)
        self.assertEqual([e['episode'] for e in result['episodes']],['EP12'])
        self.assertTrue(any('集号' in i for i in result['issues']))
        board=storage.read_yaml(self.dest/'分集/EP12/分镜.yaml')
        self.assertEqual(board['shots'][0]['camera'],'窗边')
        idx=storage.read_yaml(self.dest/'分集/EP12/旧版素材索引.yaml')
        self.assertEqual(idx['assets'][0]['shot'],board['shots'][0]['id'])
        self.assertEqual((idx['assets'][0]['take'],idx['assets'][0]['present']),('2',True))
        self.assertEqual([a['relation'] for a in idx['assets']],['adopt','registered'])
        self.assertEqual(idx['latest_version'],'v1')

    def test_protects_source_and_destination(self):
        source,ep,script,board=self.ai()
        for dest in (source,ep,self.work):
            with self.assertRaises(ValueError):
                legacy.apply_migration(source,dest)
        self.dest.mkdir()
        with self.assertRaises((ValueError,OSError)):
            legacy.apply_migration(source,self.dest)
        self.assertEqual(list(self.dest.iterdir()),[])
        self.dest.rmdir()
        (source/'02_执行/EP01').mkdir()
        with self.assertRaisesRegex(ValueError,'映射'):
            legacy.plan_migration(source,self.dest)
        (source/'02_执行/EP01').rmdir()
        private=source/'private.fountain';script.rename(private)
        try:
            script.symlink_to(private)
        except OSError as e:
            self.skipTest(f'没有链接权限：{e}')
        with self.assertRaisesRegex(ValueError,'链接'):
            legacy.apply_migration(source,self.dest)
        self.assertFalse(self.dest.exists())

    def test_retry_after_partial_update(self):
        source,ep,script,board=self.ai();legacy.apply_migration(source,self.dest)
        board['shots'][0]['camera']='上摇';self.write(ep/'分镜.yaml',board)
        script.write_text('已改稿。',encoding='utf-8')
        write=storage.atomic_write
        def fail(path,raw):
            if path.name=='导入清单.yaml':
                raise OSError('模拟清单写入失败')
            write(path,raw)
        with patch.object(storage,'atomic_write',side_effect=fail), self.assertRaises(OSError):
            legacy.apply_migration(source,self.dest)
        self.assertEqual(legacy.apply_migration(source,self.dest)['state'],'updated')
        self.assertEqual(legacy.apply_migration(source,self.dest)['state'],'unchanged')

    def test_retry_keeps_edits_made_after_a_partial_write(self):
        source,ep,script,board=self.ai()
        legacy.apply_migration(source,self.dest)
        board['shots'][0]['camera']='手持'
        self.write(ep/'分镜.yaml',board)
        script.write_text('新的旧剧本',encoding='utf-8')
        write=storage.atomic_write
        def stop_on_script(path,raw):
            if path.name=='剧本.fountain':
                raise OSError('在第二项写入前中断')
            write(path,raw)
        with patch.object(storage,'atomic_write',side_effect=stop_on_script), self.assertRaises(OSError):
            legacy.apply_migration(source,self.dest)
        # 分镜已更新到“手持”，清单仍为旧基础；作者随后在新项目中改成“平移”。
        local=self.dest/'分集/EP01/分镜.yaml'
        self.assertIn('手持',local.read_text())
        local.write_text(local.read_text().replace('手持','平移'),encoding='utf-8')
        retry=legacy.apply_migration(source,self.dest)
        self.assertEqual(retry['state'],'conflicts')
        self.assertIn('平移',local.read_text())
        self.assertIn('手持',(ep/'分镜.yaml').read_text())
        self.assertEqual((self.dest/'分集/EP01/剧本.fountain').read_bytes(),script.read_bytes())

    def test_new_source_episode_does_not_merge_into_local_episode_by_number(self):
        source, ep, script, _ = self.ai()
        legacy.apply_migration(source,self.dest)
        project.add_episode(self.dest,'EP02')
        new = source/'02_执行/第02集'
        self.write(new/'分镜.yaml', {'shots':[]})
        (script.parent/'第02集.fountain').write_bytes(b'old source only')
        result = legacy.apply_migration(source,self.dest)
        self.assertEqual(result['state'],'conflicts')
        self.assertFalse((self.dest/'分集/EP02/剧本.fountain').exists())
        self.assertFalse((self.dest/'分集/EP02/旧版素材索引.yaml').exists())

    def test_unrelated_valid_target_is_read_only(self):
        source, _, _, _ = self.ai()
        project.init_project(self.dest)
        before = {p.name:p.read_bytes() for p in self.dest.iterdir()}
        with self.assertRaises(ValueError):
            legacy.apply_migration(source,self.dest)
        self.assertEqual({p.name:p.read_bytes() for p in self.dest.iterdir()},before)


class LegacyCreativeMaterials(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base=Path(t.name)
        self.old=self.base/'旧作品'
        self.dest=self.base/'统一作品'

    def md(self,name,body):
        p=self.old/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(body,encoding='utf-8')
        return p

    def write(self,name,data):
        return self.md(name,yaml.safe_dump(data,allow_unicode=True,sort_keys=False))

    def read(self,path):
        return storage.read_yaml(self.dest/path)

    def test_live_series_production_audio_evidence_and_merge(self):
        self.md('01_全局设定/02_角色设定/阿青.md','# 角色名称：阿青\n## 故事中的角色\n- **核心目标**：找到旧站的钟\n')
        self.md('01_全局设定/02_角色设定/阿云.md','# 角色名称：阿云\n## 基本信息\n- **性格关键词**：稳重\n')
        self.md('01_全局设定/04_故事大纲/人物关系.md','# 人物关系\n## 次要关系\n'
                '| 角色A | 角色B | 关系 | 在故事中的作用 |\n|---|---|---|---|\n| 阿青 | 阿云 | 同事 | 一人看站一人修钟 |\n')
        self.md('01_全局设定/03_场地设定/钟房.md','# 场地名称：钟房\n'
                '- **具体地址**：\n绝不能携出的地址\n- **光线情况**：东窗漫射\n- **限制条件**：钟停后可拍\n')
        outline=self.md('01_全局设定/04_故事大纲/全剧大纲.md','# 全剧大纲\n## 故事核心\n停摆的钟让两位故友重逢。\n')
        self.md('01_全局设定/04_故事大纲/世界观.md','# 世界观\n## 规则\n钟声能够叫醒旧站。\n')
        self.md('01_全局设定/项目成本汇总.md','# 费用\n| 项目 | 预算 | 实际支出 | 差异 | 备注 |\n'
                '|---|---|---|---|---|\n| 道具钟 | 50元 | 44元 | -6元 | 已结 |\n')
        self.md('04_素材库/04_道具清单/道具清单.md','# 道具\n| 编号 | 道具名称 | 描述 | 存放位置 |\n'
                '|---|---|---|---|\n| CLOCK | 挂钟 | 铜边圆钟 | 私藏阁真实位置 |\n')
        ep='03_分集/第03集/'
        self.md(ep+'拍摄计划.md','## 第一天\n| 时间 | 场景 | 镜头 | 场地 | 角色 | 道具 | 备注 |\n'
                '|---|---|---|---|---|---|---|\n| 14点 | SC01 | SH02 | 钟房 | 阿青 | 挂钟 | 逆光 |\n'
                '| 场地 | 联系人 | 可用时间 |\n|---|---|---|\n| 钟房 | 联系用私名 | 15点 |\n')
        self.md(ep+'素材/实拍/素材归档说明.md','| 文件名 | 机位 | 镜次 | 对应分镜 | 时长 | 质量 | 备注 |\n'
                '|---|---|---|---|---|---|---|\n| V02.mov | A | 2 | SC01-02 | 5秒 | OK | 取前半 |\n')
        self.md(ep+'音频/现场录音/录音记录.md','## REC5\n- **同步偏移**：-120ms\n- **设备设置**：单声道\n')
        self.md(ep+'剪辑/剪辑笔记.md','## 时间线结构\n| 时间段 | 对应场景/镜头 | 源入点 | 源出点 |\n'
                '|---|---|---|---|\n| 00:02–00:05 | SC01-02 | 4秒 | 7秒 |\n')
        self.md(ep+'_审查/审查记录.md','## 素材级\n| 记录号 | 版本 | 证据 | 结论 |\n'
                '|---|---|---|---|\n| R-17 | v3 | 留证/色块.png | 需重调 |\n')
        source_mappings={p.relative_to(self.old):p.read_bytes() for p in self.old.rglob('*') if p.is_file()}
        legacy.apply_migration(self.old,self.dest)
        self.assertEqual(source_mappings,{p.relative_to(self.old):p.read_bytes() for p in self.old.rglob('*') if p.is_file()})
        native=self.read('系列设定/系列设定.yaml')
        char=next(c for c in native['characters'].values() if c['name']=='阿青')
        self.assertEqual(char['goal'],'找到旧站的钟')
        self.assertEqual(char['relationships'],['阿云：同事'])
        self.assertEqual({w['name'] for w in native['world'].values()},{'钟房','世界观','挂钟'})
        self.assertEqual(self.read('立项稿.yaml')['premise'],'停摆的钟让两位故友重逢。')
        shared=self.read('系列设定/旧版制作资料.yaml')
        historical=self.read('分集/EP03/旧版制作资料.yaml')
        from muxia.legacy_materials import validate_archive
        validate_archive(shared);validate_archive(historical,'EP03')
        self.assertEqual({x['category'] for x in historical['documents']},{'plan','log','recording','edit','review'})
        indexed={x['category']:x['items'] for x in historical['documents']}
        self.assertTrue(any(i.get('timing',{}).get('sync_offset_ms')==-120 for i in indexed['recording']))
        cue=indexed['edit'][0]
        self.assertEqual(cue['timing'],{'timeline_ms':2000,'timeline_out_ms':5000,'source_in_ms':4000,'source_out_ms':7000})
        self.assertEqual(indexed['review'][0]['status'],'pending')
        self.assertTrue(any('留证/色块.png' in item['original'] for item in indexed['review']))
        self.assertFalse((self.dest/'分集/EP03/交付登记.yaml').exists())
        combined=str(shared)+str(historical)+str(native)
        for private in ('私藏阁真实位置','绝不能携出的地址','联系用私名'):
            self.assertNotIn(private,combined)
        self.assertEqual(legacy.apply_migration(self.old,self.dest)['state'],'unchanged')
        # Native per-file comparisons keep a local rewrite while the historical source snapshot advances.
        p=self.dest/'立项稿.yaml'
        p.write_text('premise: 我自己的续稿',encoding='utf-8')
        outline.write_text('# 全剧大纲\n## 故事核心\n旧项目也写了新版。\n',encoding='utf-8')
        changes=legacy.apply_migration(self.old,self.dest)
        self.assertEqual(next(c for c in changes['changes'] if c['target']=='立项稿.yaml')['action'],'conflict')
        self.assertEqual(self.read('立项稿.yaml')['premise'],'我自己的续稿')

    def test_ai_character_timeline_review_scope_and_private_rows(self):
        self.write('01_内容/剧集总览/剧集总览.yaml',{'project':{'name':'钟房','episode_duration':'45秒'},'episodes':[{'episode':'第02集'}]})
        self.write('01_内容/角色/阿青.yaml',{'role':{'name':'阿青','personality':['耐心']},'appearance':{'zh':'墨色衬衫'},
                   'account':{'password':'不能携带'}})
        self.write('01_内容/场景/站房.yaml',{'scene':{'name':'站房','type':'室内'},'visual':{'lighting':'斜射光'}})
        self.write('01_内容/确认记录.yaml',{'需求引导':{'内容级':{'主题故事':'两个人修一只钟。'}}})
        ep='02_执行/第02集/'
        self.write(ep+'状态.yaml',{'episode':{'id':'第02集'},'cost':{'total_credits':35}})
        self.write(ep+'时间轴.yaml',{'episode':'第02集','shots':[{'shot':'镜头01','video_original':'资产/镜头视频/A.mp4',
                       'start_time_s':2.5,'end_time_s':6,'voice_over_file':'资产/音频/vo.wav'}]})
        self.write('05_审查/记录/第02集_G2_aa11.yaml',
                   {'episode':'第02集','gate':'G2','asset':'资产/关键帧/F.png','review_note':'画面右侧有日期牌',
                    'version':'v2','items':[{'id':'R1','note':'留证/SH01.png'}],'api_key':'不能携带'})
        self.write('05_审查/记录/第02集_G3.yaml',{'episode':'第09集','review_note':'另一集的私稿不得并入'})
        legacy.apply_migration(self.old,self.dest)
        material=self.read('分集/EP02/旧版制作资料.yaml')
        text=str(material)
        self.assertIn('画面右侧有日期牌',text)
        self.assertIn('内部集号',text)
        self.assertNotIn('另一集的私稿不得并入',text)
        self.assertNotIn('不能携带',str(self.read('系列设定/旧版制作资料.yaml'))+text)
        timeline=next(d for d in material['documents'] if d['category']=='edit')
        self.assertTrue(any(i.get('timing',{}).get('timeline_ms')==2500 for i in timeline['items']))
        self.assertEqual(self.read('立项稿.yaml'),{'premise':'两个人修一只钟。','target_duration_s':45.0})
        self.assertFalse((self.dest/'分集/EP02/素材索引.yaml').exists())
        self.assertEqual(project.open_record(self.dest,'EP02')['stage_runs'],[])
