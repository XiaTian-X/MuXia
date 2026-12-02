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
