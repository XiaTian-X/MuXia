"""本机挂载只改变读取位置，来源、选择、版本与可携记录沿用同一逻辑路径。"""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from muxia import media, media_roots, project, stages, storage


class ExternalMediaRoots(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base=Path(t.name)
        self.root=self.base/'作品';project.init_project(self.root)
        project.add_episode(self.root,'EP01')
        project.add_episode(self.root,'EP02')
        self.drive=self.base/'测试盘';self.drive.mkdir()
        self.raw=b'fictional fixture'
        self.logical='分集/EP01/素材/机位甲/001.mov'

    def index(self,eid,logical,raw,asset='T1'):
        # 在没有平台或媒体工具的环境也能验证重连。真实流探测在独立用例中执行。
        rec={'id':asset,'version':'v1','source':'capture','path':logical,'size_bytes':len(raw),
             'sha256':hashlib.sha256(raw).hexdigest(),'duration_ms':1000,'streams':['video']}
        media._save(self.root,eid,'素材索引.yaml',{'assets':[rec],'selections':[]})

    def test_binding_relocation_does_not_change_portable_data(self):
        first=self.drive/'机位甲/001.mov';first.parent.mkdir();first.write_bytes(self.raw)
        self.index('EP01',self.logical,self.raw)
        index=self.root/'分集/EP01/素材索引.yaml';original=index.read_bytes()
        r=media_roots.bind_root(self.root,'EP01',self.drive)
        self.assertEqual((r['state'],r['verified_files']),('bound',1))
        self.assertEqual(media._source(self.root,'EP01',self.logical),first.resolve())
        private=self.root/'private/媒体根绑定.yaml';before=private.read_bytes()
        wrong=self.base/'错误盘';wrong.mkdir()
        with self.assertRaisesRegex(ValueError,'缺少'):
            media_roots.bind_root(self.root,'EP01',wrong)
        (wrong/'机位甲').mkdir();(wrong/'机位甲/001.mov').write_bytes(b'other')
        with self.assertRaisesRegex(ValueError,'摘要'):
            media_roots.bind_root(self.root,'EP01',wrong)
        self.assertEqual(private.read_bytes(),before)
        self.drive.rename(self.base/'改名')
        self.assertFalse(media._source(self.root,'EP01',self.logical).exists())
        media_roots.bind_root(self.root,'EP01',self.base/'改名')
        self.assertEqual(media._source(self.root,'EP01',self.logical).read_bytes(),self.raw)
        media_roots.bind_root(self.root,'EP01',clear=True)
        self.assertFalse(media._source(self.root,'EP01',self.logical).exists())
        self.assertEqual(index.read_bytes(),original)

    def test_partial_shared_scope_and_link_boundary(self):
        self.index('EP01',self.logical,self.raw)
        (self.drive/'001.mov').write_bytes(self.raw)
        media_roots.bind_root(self.root,'EP01',self.drive,prefix='机位甲')
        shared=self.base/'共享';shared.mkdir()
        (shared/'intro.wav').write_bytes(b'common')
        self.index('EP02','共享素材/intro.wav',b'common')
        media_roots.bind_root(self.root,directory=shared,shared=True)
        self.assertEqual(media._source(self.root,'EP01','共享素材/intro.wav').read_bytes(),b'common')
        with self.assertRaises(ValueError):
            media._source(self.root,'EP02',self.logical)
        local=self.root/self.logical;local.parent.mkdir(parents=True);local.write_bytes(self.raw)
        self.assertEqual(media._source(self.root,'EP01',self.logical),local.resolve())
        with self.assertRaises(ValueError):
            media_roots.bind_root(self.root,'EP01',self.root/'分集/EP02')
        outside=self.base/'outside.wav';outside.write_bytes(b'outsider')
        try:
            (shared/'link.wav').symlink_to(outside)
        except OSError as exc:
            self.skipTest(f'符号链接不可用：{exc}')
        with self.assertRaisesRegex(ValueError,'链接'):
            media._source(self.root,'EP02','共享素材/link.wav')

    def test_external_cover_in_channel_package(self):
        from types import SimpleNamespace
        from muxia import delivery
        cover = self.drive/'cover.png'
        cover.write_bytes(b'fixture cover')
        media_roots.bind_root(self.root,'EP01',self.drive)
        logical = '分集/EP01/素材/cover.png'
        report = SimpleNamespace(returncode=0,stdout='{"streams":[{"codec_name":"png","width":16,"height":16}]}')
        with patch.object(delivery.subprocess,'run',return_value=report) as probe:
            info = delivery._cover(self.root,'EP01',logical)
            self.assertEqual(probe.call_args.args[0][-1],str(cover.resolve()))
        movie = '分集/EP01/交付/candidate.mp4'
        (self.root/movie).parent.mkdir()
        (self.root/movie).write_bytes(b'fixture candidate')
        candidate = delivery._file_info(self.root,'EP01',movie)
        package = (self.root/movie).parent/'待发布/test/渠道资料.yaml'
        delivery._package_files(self.root,'EP01',{'cover':info,'movie_file':'成片.mp4'},
                                {'candidate':candidate},package,b'manifest')
        self.assertEqual((package.parent/'封面.png').read_bytes(),cover.read_bytes())

    def test_register_external_source_with_simulated_probe(self):
        (self.drive/'音轨.wav').write_bytes(b'fictional audio fixture')
        media_roots.bind_root(self.root,'EP01',self.drive)
        r=stages.open_stage(self.root,'05','EP01')['run_id']
        stages.answer_stage(self.root,r,'human','我登记收回的音轨。','EP01')
        logical='分集/EP01/素材/音轨.wav'
        with patch.object(media,'_probe',return_value={'duration_ms':100,'streams':['audio'],'streams_ms':{'audio':100}}) as probe:
            rec=media.register(self.root,'EP01',r,'AUD','v1',logical,'recording')
        probe.assert_called_once_with((self.drive/'音轨.wav').resolve())
        self.assertEqual(rec['path'],logical)
        self.assertEqual(rec['sha256'],hashlib.sha256((self.drive/'音轨.wav').read_bytes()).hexdigest())
        self.assertFalse((self.root/logical).exists())
