"""隔离资料盘点、版本留存和撤回。"""
from contextlib import redirect_stdout, redirect_stderr
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave
import zipfile

from muxia import cli, project


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree(root):
    return {p.relative_to(root).as_posix():sha(p) for p in root.rglob('*') if p.is_file()}


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,HOME=str(self.home),USERPROFILE=str(self.home)))
        self.root = self.home/'作品'
        self.slot = 'EP07'
        self.base = '分集/EP07/'
        project.init_project(self.root,kind='series')
        project.add_episode(self.root,self.slot)
        self.ep = self.root/self.base
        self.out = self.home/'单独还原'
        self.store = self.home/'库'

    def file(self, name, data):
        p = self.root/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(data if isinstance(data,bytes) else data.encode())
        return p

    def run_cli(self, action, *options, fail=None):
        args=['library',action]
        if action not in ('restore','export'):
            args += [str(self.root),'--episode',self.slot]
        buf=io.StringIO()
        with redirect_stdout(buf),redirect_stderr(io.StringIO()):
            code=cli.main([*args,*map(str,options),'--json'])
        obj=json.loads(buf.getvalue())
        self.assertEqual(code,2 if fail else 0,obj)
        if fail:
            self.assertIn(fail,obj['error']['message'])
        else:
            return obj['data']

    def apply(self,*args):
        first=self.run_cli(*args)
        self.assertFalse(first['applied'])
        result=self.run_cli(*args,'--apply',first['preview_sha256'])
        self.assertTrue(result['applied'])
        return result

    def test_inspect_versions_and_zip(self):
        art=self.file(self.base+'版本/一/底图.svg','<svg>data:image/png;base64,'+'w'*1040000+'</svg>')
        self.file(self.base+'版本/二/底图.svg','新版')
        self.file(self.base+'版本/二/媒体核对.json',json.dumps({
            'source':'一','inputs':{'底图.svg':sha(art)},'take_sha256':'a'*64,
            'other':{'source_sha256':'b'*64}}))
        self.file(self.base+'版本/二/校验.sha256',sha(art)+'  ../一/底图.svg\n'+'a'*64+'  ../../../../../../私件.wav')
        self.file(self.base+'检查.csv','时间,比例,包内路径\n1.05,-0.05,片内/虚构.jpg\n2.0,0.062,文字.srt')
        self.file('共享素材/镜头.svg',art.read_bytes())
        self.file(self.base+'旧审阅.html',b'a'*(16*1024*1024+1))
        with zipfile.ZipFile(self.ep/'交接.zip','w') as z:
            z.writestr('说明.txt','只有包内')
            z.writestr('封面.svg',art.read_bytes())
        with zipfile.ZipFile(self.ep/'异常.zip','w') as z:
            z.writestr('../不允许.txt','不应落地')
        before=tree(self.home)
        report=self.run_cli('inspect')
        self.assertEqual(tree(self.home),before)
        self.assertEqual(report['duplicate_bytes'],art.stat().st_size)
        self.assertEqual([r['path'] for r in report['references'] if r['kind']=='dependency'],
                         [self.base+'版本/一/底图.svg'])
        self.assertEqual(sorted(r['status'] for r in report['unresolved']),['outside','unmatched_hash','unmatched_hash'])
        self.assertEqual([z['unmatched'] for z in report['archives'] if z['complete']],[['说明.txt']])
        self.assertEqual(sum(not z['complete'] for z in report['archives']),1)
        self.assertTrue(any(w.get('inline') for w in report['warnings']))

    def test_incremental_and_independent_export(self):
        name=self.base+'剪辑'
        self.file(name+'/画面.mp4',b'picture')
        self.file(name+'/副本/图.mp4',b'picture')
        self.file(name+'/字.srt','甲')
        (self.root/name/'空目录').mkdir()
        args=['save','--source',name,'--store',self.store,'--version']
        before=tree(self.root)
        preview=self.run_cli(*args,'v1')
        self.assertFalse(self.store.exists())
        self.assertEqual(preview['added_objects'],2)
        first=self.apply(*args,'v1')
        self.assertEqual(before,tree(self.root))
        self.file(name+'/字.srt','乙')
        self.run_cli(*args,'v1',fail='已保存')
        second=self.apply(*args,'v2')
        self.assertEqual(second['added_bytes'],3)
        self.assertEqual(len(list((self.store/'objects').iterdir())),3)
        self.apply('restore','--store',self.store,'--version','v1','--out',self.out,
                   '--expect',first['manifest_sha256'])
        self.assertEqual(tree(self.out),{n:h for n,h in before.items() if n.startswith(name+'/')})
        self.assertTrue((self.out/name/'空目录').is_dir())
        self.run_cli('restore','--store',self.store,'--version','v1','--out',self.out,fail='覆盖')
        dest=self.home/'交付'
        self.apply('export','--store',self.store,'--version','v2','--out',dest)
        self.store.rename(self.home/'断开')
        self.apply('restore','--bundle',dest,'--out',self.home/'还原乙','--expect',second['manifest_sha256'])
        self.assertEqual((self.home/'还原乙'/name/'字.srt').read_bytes(),'乙'.encode())

    def test_old_inputs_overlaps_and_damaged_object(self):
        name=self.base+'剪辑'
        f=self.file(name+'/字.srt','甲')
        args=['save','--source',name,'--store',self.store,'--version','one']
        old=self.run_cli(*args)['preview_sha256']
        f.rename(f.with_suffix('.old'))
        self.file(name+'/字.srt','甲')
        self.run_cli(*args,'--apply',old,fail='失效')
        self.assertFalse(self.store.exists())
        self.run_cli(*args,'--store',self.ep/'库',fail='作品外')
        self.run_cli(*args,'--source',name+'/../../x',fail='路径')
        self.apply(*args)
        obj=next((self.store/'objects').iterdir())
        obj.write_bytes(b'wrong')
        self.run_cli('restore','--version','one','--store',self.store,'--out',self.out,fail='不符')
        self.assertFalse(self.out.exists())

    def test_history_and_active_uses(self):
        people='系列设定/角色/'
        a,b=people+'旧版',people+'新版'
        old=self.file(a+'/定稿/人.png','相同')
        draft=self.file(a+'/试稿.png','相同')
        self.file(a+'/说明.md','保留理由')
        current=self.file(b+'/人.png','新形象')
        self.file(b+'/文件校验.sha256',sha(current)+'  人.png')
        oldref=dict(asset=draft.relative_to(self.root).as_posix(),version=sha(draft))
        board={'shots':[dict(id='S3',picture=dict(references=[dict(asset=b+'/人.png')]),
                             previous_revisions=[dict(references=[oldref])])]}
        self.file(self.base+'分镜.yaml',json.dumps(board,ensure_ascii=False))
        self.file(self.base+'换版前/分镜.yaml',json.dumps({'shots':[{'picture':{'references':[oldref]}}]}))
        self.file(self.base+'复盘/首轮/索引.csv','作品根下路径,SHA-256,同内容组\n'+
                  old.relative_to(self.root).as_posix()+','+sha(old)+',G1')
        args=['organize','--current',b,'--archive',a,'--out',self.out]
        before=tree(self.root)
        report=self.apply(*args)
        self.assertEqual(sorted(row['kind'] for row in report['history']),['history','snapshot','snapshot'])
        self.assertEqual(tree(self.root),before)
        self.assertEqual(tree(self.out/'现用'),
                         {'新版/人.png':sha(current),'新版/文件校验.sha256':sha(self.root/b/'文件校验.sha256')})
        self.assertEqual(len(tree(self.out/'历史归档')),3)
        self.apply('restore','--bundle',self.out,'--out',self.home/'回退','--expect',report['manifest_sha256'])
        self.assertEqual(tree(self.home/'回退'/people),tree(self.root/people))
        bad=self.file(a+'/文件校验.sha256','0'*64+'  定稿/人.png')
        self.run_cli(*args,'--out',self.home/'禁止',fail='校验冲突')
        bad.unlink()
        board['shots'][0]['picture']['references']=[dict(oldref,role='旧稿')]
        self.file(self.base+'分镜.yaml',json.dumps(board,ensure_ascii=False))
        self.run_cli(*args,'--out',self.home/'禁止',fail='仍有')
        board['shots'][0]['picture']['references']=[]
        board['sound_cues']=[dict(source=a+'/定稿/人.png')]
        self.file(self.base+'分镜.yaml',json.dumps(board,ensure_ascii=False))
        self.run_cli(*args,'--out',self.home/'禁止',fail='仍有')
        self.assertFalse((self.home/'禁止').exists())

    def test_cache_authority_and_roundtrip(self):
        src=self.ep/'录音.wav'
        with wave.open(str(src),'wb') as w:
            w.setparams((1,2,8000,0,'NONE','not compressed'))
            w.writeframes(b'\x01\x00'*8000)
        original=sha(src)
        source=['--source',self.base+'录音.wav']
        path=self.apply('peaks',*source)['cache']
        original_cache=sha(self.root/path)
        q=['quarantine',*source,'--out',self.out]
        old=self.run_cli(*q)['preview_sha256']
        self.file(self.base+'新证据.json','{}')
        self.run_cli(*q,'--apply',old,fail='失效')
        evidence=self.file(self.base+'新证据.json',json.dumps(dict(path=path)))
        self.run_cli(*q,fail='引用')
        evidence.unlink()
        self.assertTrue(self.run_cli('inspect')['cache'][0]['eligible'])
        self.apply(*q)
        self.assertFalse((self.root/path).exists())
        self.apply('recover','--bundle',self.out)
        self.assertEqual(sha(self.root/path),original_cache)
        self.run_cli('recover','--bundle',self.out,fail='覆盖')
        self.assertEqual(sha(src),original)
        (self.root/path).write_bytes(b'not a cache')
        self.run_cli(*q,'--out',self.home/'另',fail='不符')

    def wave_cache(self):
        audio = self.ep/'实录.wav'
        with wave.open(str(audio),'wb') as w:
            w.setparams((1,2,8000,0,'NONE','not compressed'))
            w.writeframes(b'\x10\x00'*4000)
        flags = ['--source',self.base+'实录.wav']
        path = self.apply('peaks',*flags)['cache']
        return audio, path, ['quarantine',*flags,'--out',self.out]

    def test_first_row_and_large_page_cache_evidence(self):
        audio,path,q = self.wave_cache()
        f = self.file(self.base+'时间线.csv','1,'+path+'\n')
        self.assertFalse(self.run_cli('inspect')['cache'][0]['eligible'])
        self.run_cli(*q,fail='时间线.csv')
        f.unlink()
        page = self.file(self.base+'预览.html',b'<html>'+b'A'*(16*1024*1024)+b'</html>')
        self.assertTrue(self.run_cli('inspect')['cache'][0]['eligible'])
        old = self.run_cli(*q)['preview_sha256']
        with page.open('ab') as stream:
            stream.write(('<a href="'+path+'">波形</a>').encode())
        entry = self.run_cli('inspect')['cache'][0]
        self.assertFalse(entry['eligible'])
        self.assertIn('预览.html', entry['reason'])
        self.run_cli(*q,'--apply',old,fail='预览.html')
        self.assertTrue((self.root/path).exists())
        self.assertFalse(self.out.exists())

    def test_same_file_changed_while_quarantining(self):
        from muxia import storage
        audio,path,q = self.wave_cache()
        token = self.run_cli(*q)['preview_sha256']
        write = storage.atomic_write

        def changed(dst,raw):
            write(dst,raw)
            if dst.name=='receipt.json':
                audio.write_bytes(b'new recording')
        with patch.object(storage,'atomic_write',side_effect=changed):
            self.run_cli(*q,'--apply',token,fail='已变')
        self.assertEqual(audio.read_bytes(),b'new recording')
        self.assertTrue((self.root/path).is_file())
        self.assertFalse((self.out/'waveform.json').exists())

    def test_different_episode_and_untrusted_manifest(self):
        self.file(self.base+'封存/样片.mov',b'clip')
        self.file('共享素材/标牌.svg','图')
        args=['save','--source',self.base+'封存','--store',self.store,'--include','共享素材/标牌.svg']
        self.apply(*args,'--version','take1')
        project.add_episode(self.root,'EP08')
        self.file('分集/EP08/封存/样片.mov',b'clip')
        self.run_cli(*args,'--version','take2','--episode','EP08','--source','分集/EP08/封存',fail='同一作品')
        manifest = self.store/'versions/take1.json'
        data=json.loads(manifest.read_bytes())
        data['files']['../../旁路']=data['files'].pop('共享素材/标牌.svg')
        manifest.write_bytes(json.dumps(data).encode())
        self.run_cli('restore','--version','take1','--store',self.store,'--out',self.out,fail='路径')
        self.assertFalse(self.out.exists())

    def test_organize_rechecks_active_references_before_publish(self):
        from muxia import library_versions as versions
        current='系列设定/画稿/当季'
        old='系列设定/画稿/前季'
        self.file(current+'/车站.svg','今')
        old_art=old+'/分层/站台.png'
        self.file(old_art,'旧')
        args=['organize','--current',current,'--archive',old,'--out',self.out]
        preview=self.run_cli(*args)
        write=versions._materialize

        def race(*a,**kw):
            write(*a,**kw)
            self.file(self.base+'分镜.yaml',json.dumps({'sound_cues':[{'source':old_art}]}))
        with patch.object(versions,'_materialize',side_effect=race):
            self.run_cli(*args,'--apply',preview['preview_sha256'],fail='变化')
        self.assertFalse(self.out.exists())
        self.assertTrue((self.root/old_art).exists())
        self.file('系列设定/画稿/无关/文字.txt','别动')
        self.run_cli('organize','--current',current,'--archive','系列设定/画稿/无关',
                     '--out',self.out,fail='不含角色图片')

    def test_interrupted_save_never_publishes_partial_version(self):
        from muxia import library_versions as versions
        folder=self.base+'独立交付'
        source=self.file(folder+'/配图.png',b'version-a')
        args=['save','--source',folder,'--store',self.store,'--version']
        self.apply(*args,'first')
        source.write_bytes(b'version-b')
        old=tree(self.store/'versions')
        token=self.run_cli(*args,'second')['preview_sha256']
        publish=versions._publish_file

        def interrupt(path,fill):
            if path.name=='second.json':
                raise OSError('模拟发布中断')
            publish(path,fill)
        with patch.object(versions,'_publish_file',side_effect=interrupt):
            self.run_cli(*args,'second','--apply',token,fail='中断')
        self.assertEqual(tree(self.store/'versions'),old)
        self.assertEqual(self.apply(*args,'second')['added_objects'],0)
        self.apply('restore','--store',self.store,'--version','first','--out',self.out)
        self.assertEqual((self.out/folder/'配图.png').read_bytes(),b'version-a')

    def test_ambiguous_and_linked_paths_never_export(self):
        folder=self.base+'资料'
        src=self.file(folder+'/原图.png',b'data')
        args=['save','--source',folder,'--store',self.store,'--version','v1']
        self.run_cli(*args,'--version','../else',fail='版号')
        self.run_cli(*args,'--include',self.base+'private/签字',fail='路径')
        if os.name=='posix':
            link=src.with_name('引用.png')
            link.symlink_to(src)
            self.run_cli(*args,fail='链接')
            link.unlink()
            os.link(src,link)
            self.run_cli(*args,fail='链接')
        self.assertFalse(self.store.exists())

    def test_sibling_locations_keep_source_confined(self):
        from contextlib import chdir

        directory=self.home/'命令'
        directory.mkdir()
        self.file(self.base+'目录/底板.png','素材')
        with chdir(directory):
            args=['save','--source',self.base+'目录','--store','../版本库','--version','a']
            result=self.apply(*args)
            self.assertEqual(result['output'],str(self.home/'版本库'))
            self.run_cli('restore','--store','../版本库','--version','a','--out',
                         '../作品/分集/EP07/越界',fail='作品外')
            self.apply('restore','--store','../版本库','--version','a','--out','../预览')
        self.assertEqual((self.home/'预览'/(self.base+'目录/底板.png')).read_text(),'素材')

    def test_local_absolute_waveform_references(self):
        _, path, q = self.wave_cache()
        for name, value in [('清单.csv','42,'+str(self.root/path)),
                            ('预览.html','<a href="'+(self.root/path).as_uri()+'">对画</a>'),
                            ('备注.md',sha(self.root/path))]:
            with self.subTest(name=name):
                doc = self.file(self.base+name,value)
                try:
                    self.run_cli(*q,fail=name)
                    self.assertFalse(self.out.exists())
                finally:
                    doc.unlink()

    def test_plain_cli_after_saving_and_expanding(self):
        folder = self.base+'画稿'
        self.file(folder+'/旧.png', '旧')
        self.file(folder+'/新.png', '新')

        def run(action, *options):
            args = ['library', action]
            if action not in ('export', 'restore'):
                args += [str(self.root), '--episode', self.slot]
            args.extend(map(str, options))
            for attempt in range(2):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    self.assertEqual(cli.main(args), 0)
                if attempt == 0:
                    self.assertIn('只读预览', buf.getvalue())
                    args.extend(['--apply', buf.getvalue().split()[-1]])
                else:
                    self.assertIn('已完成', buf.getvalue())

        run('save', '--source', folder, '--store', self.store, '--version', 'v1')
        run('export', '--store', self.store, '--version', 'v1', '--out', self.home/'交接')
        run('restore', '--bundle', self.home/'交接', '--out', self.out)
        run('organize', '--current', folder+'/新.png', '--archive', folder+'/旧.png',
            '--out', self.home/'整理')

    def test_nested_project_boundary(self):
        nested = '共享素材/他作'
        project.init_project(self.root/nested, kind='series')
        project.add_episode(self.root/nested, 'EP02')
        art = nested+'/分集/EP02/稿.png'
        self.file(art, '另一个作品')
        report = self.run_cli('inspect')
        self.assertFalse(any(p.startswith(nested+'/') for p in report['files']))
        self.assertIn(nested, {w['path'] for w in report['warnings']})
        for source in (nested, nested+'/分集/EP02', art):
            self.run_cli('save', '--source', source, '--store', self.store,
                         '--version', 'other', fail='其他作品')
        self.assertFalse(self.store.exists())

    def test_literal_percent_names_and_ambiguous_links(self):
        old, current = '系列设定/画稿/原%20图.png', '系列设定/画稿/新.png'
        self.file(old, '现行图')
        self.file(current, '备选图')
        self.file(self.base+'分镜.yaml', json.dumps({'shots':[{'picture':{'references':[{'asset':old}]}}]}))
        args = ['organize', '--current', current, '--archive', old, '--out', self.out]
        self.run_cli(*args, fail='仍有')
        self.file(old.replace('%20', ' '), '同名')
        self.run_cli(*args, fail='冲突')
        self.assertFalse(self.out.exists())

    def test_cache_evidence_in_scripts_and_other_documents(self):
        _, path, args = self.wave_cache()
        preview = self.run_cli(*args)['preview_sha256']
        for ext in ('cjs', 'mjs', 'jsonl', 'ndjson', 'xml', 'fcpxml', 'toml', 'vtt', 'srt', 'custom'):
            with self.subTest(ext=ext):
                name = '时间轴.'+ext
                doc = self.file(self.base+name, json.dumps({'path':path}, ensure_ascii=False))
                self.assertFalse(self.run_cli('inspect')['cache'][0]['eligible'])
                self.run_cli(*args, '--apply', preview, fail=name)
                self.assertTrue((self.root/path).is_file())
                self.assertFalse(self.out.exists())
                doc.unlink()

    def test_new_reference_during_final_wave_rebuild(self):
        from muxia import library_cache
        _, path, args = self.wave_cache()
        preview = self.run_cli(*args)['preview_sha256']
        build = library_cache._build

        def changed(*a):
            result = build(*a)
            if (self.out/'receipt.json').exists():
                self.file(self.base+'后加.csv', '1,'+path)
            return result
        with patch.object(library_cache, '_build', side_effect=changed):
            self.run_cli(*args, '--apply', preview, fail='已变')
        self.assertTrue((self.root/path).is_file())
        self.assertFalse((self.out/'waveform.json').exists())
