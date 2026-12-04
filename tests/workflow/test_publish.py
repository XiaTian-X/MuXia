"""频道、可见性、签核版本与断点续传。云端和媒体检测统一使用替身。"""
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from muxia import delivery, project, publish, record_pack, remote, stages, work_items


CHANNEL = 'UC' + 'a' * 22
VIDEO = 'abc1234ABCD'
SESSION = 'https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=private-session'
AUTHORIZATION = '模拟发行负责人的本次具体授权'
MOVIE = b'unit-test-movie'
MEDIA_INFO = {'container':'mp4','duration_ms':1000,'video_codec':'h264','width':16,'height':16,'fps':'25','decoded':True}


class YouTube:
    def __init__(self):
        self.token = 'mock-' + uuid4().hex
        self.channel = CHANNEL
        self.calls = []
        self.privacy = None
        self.resource = {}
        self.received = bytearray()
        self.drop_response = False
        self.crash_at_bytes = None
        self.gone = False
        self.processing = False

    def request(self, method, url, hosts, headers, body=None, *, ok=(200,201,202)):
        self.calls.append((method,url,body))
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        assert headers['Authorization'] == 'Bearer ' + self.token
        if method == 'GET' and parts.path.endswith('/channels'):
            assert query['mine'] == ['true']
            return 200, {}, {'items':[{'id':self.channel}]}
        if method == 'POST' and parts.path.endswith('/videos'):
            self.resource = body
            assert query['notifySubscribers'] == ['false']
            return 200, {'location':SESSION}, {}
        if method == 'PUT' and url == SESSION:
            if self.gone:
                return 404, {}, {}
            if body:
                self.range_check(headers,body)
                self.received.extend(body)
                if self.drop_response or self.crash_at_bytes == len(self.received):
                    self.drop_response = False
                    raise remote.RemoteError('模拟平台已接收而连接中断')
            if len(self.received) == len(MOVIE):
                return 201, {}, {'id':VIDEO}
            return 308, {'range':'bytes=0-'+str(len(self.received)-1)} if self.received else {}, {}
        if method == 'GET' and parts.path.endswith('/videos'):
            assert query['id'] == [VIDEO]
            status = {**self.resource['status'], 'uploadStatus':'uploaded' if self.processing else 'processed'}
            if self.privacy:
                status['privacyStatus'] = self.privacy
            return 200, {}, {'items':[{'id':VIDEO, 'snippet':dict(self.resource['snippet'],channelId=self.channel),
                                       'status':status, 'fileDetails':{'fileSize':str(len(MOVIE))}}]}
        if method == 'POST' and parts.path.endswith('/thumbnails/set'):
            assert query['videoId'] == [VIDEO] and body == b'cover'
            return 200, {}, {'kind':'youtube#thumbnailSetResponse','items':[{}]}
        raise AssertionError((method,parts.path))

    def range_check(self,headers,body):
        start = len(self.received)
        assert headers['Content-Range'] == f'bytes {start}-{start+len(body)-1}/{len(MOVIE)}'
        assert body == MOVIE[start:start+len(body)]

    def posts(self, endpoint='videos'):
        return [c for c in self.calls if c[0] == 'POST' and urlsplit(c[1]).path.endswith('/'+endpoint)]


class PublishWorkflow(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / '作品'
        self.ep = 'EP01'
        project.init_project(self.root)
        project.add_episode(self.root,self.ep)
        def start(stage):
            run = stages.open_stage(self.root, stage,self.ep)['run_id']
            stages.answer_stage(self.root,run,'human','同意本轮由人定稿',self.ep)
            return run
        seven, self.run = start('07'),start('08')
        self.name = '分集/EP01/交付/手剪/短片.mp4'
        self.movie = self.root / self.name
        self.movie.parent.mkdir(parents=True)
        self.movie.write_bytes(MOVIE)
        with patch.object(delivery,'_technical',return_value=MEDIA_INFO):
            review = delivery.review(self.root,self.ep,seven,'v1',self.name,'human','human','approve',
                                     '测试画面','测试静音',silent=True,edit_note='测试剪辑版')
        self.review_id = review['id']
        self.api = YouTube()
        self.enterContext(patch.object(remote,'call',side_effect=self.api.request))
        self.enterContext(patch.dict(os.environ,{'MUXIA_YOUTUBE_TOKEN':self.api.token}))
        self.enterContext(patch.object(remote,'response',side_effect=AssertionError('禁止真实网络')))

    def package(self, **opts):
        with patch.object(delivery,'_cover',side_effect=lambda root,ep,rel: delivery._file_info(root,ep,rel,cover=True)):
            return delivery.prepare(self.root,self.ep,self.run,self.review_id,'YouTube','片名','说明','human',**opts)
    def prepare(self,package=None,**opts):
        package = package or self.package()
        return publish.prepare(self.root,self.ep,self.run,package['id'],CHANNEL,
                               opts.pop('visibility','private'),AUTHORIZATION,'human',**opts)
    def send(self,r):
        return publish.send(self.root,self.ep,self.run,r['id'])
    def cancel(self,r):
        return publish.cancel(self.root,self.ep,self.run,r['id'])

    def test_manifest_disclosure_account_cover_and_completed_repeat(self):
        cover = '分集/EP01/交付/封面.png'
        (self.root / cover).write_bytes(b'cover')
        p = self.package(disclosure='合成片段说明',cover=cover)
        r = self.prepare(p, made_for_kids=False,synthetic=True)
        self.assertEqual(self.api.calls,[])
        self.api.channel = 'UC' + 'b'*22
        with self.assertRaisesRegex(ValueError,'频道'):
            self.send(r)
        self.assertEqual(self.api.posts(),[])
        self.api.channel = CHANNEL
        self.api.processing = True
        self.assertEqual(self.send(r)['state'],'processing')
        self.assertFalse(self.api.posts('set'))
        self.assertEqual(self.api.resource['snippet']['description'],'说明\n\n合成片段说明')
        self.assertEqual(self.api.resource['status'],{'privacyStatus':'private','selfDeclaredMadeForKids':False,'containsSyntheticMedia':True})
        self.api.processing = False
        got = self.send(r)
        self.assertEqual(got['state'],'complete')
        self.assertEqual(got['observed_visibility'],'private')
        self.assertTrue(got['cover_uploaded'])
        self.assertEqual(len(self.api.posts('set')),1)
        count = len(self.api.calls)
        self.assertEqual(self.send(r),got)
        self.assertEqual(len(self.api.calls),count)
        local = (self.root/'分集/EP01/发布委托.yaml').read_text()
        for sensitive in (AUTHORIZATION,self.api.token,'private-session'):
            self.assertNotIn(sensitive,local)
        event = delivery._ledger(self.root,self.ep)[1]['events'][-1]
        self.assertEqual((event['method'],event['channel_receipt']),('youtube-api','https://youtu.be/'+VIDEO))

    def test_partial_and_final_response_lost_resumes_original_session(self):
        r = self.prepare()
        self.api.crash_at_bytes = 4
        with patch.object(publish,'_CHUNK',4):
            with self.assertRaisesRegex(ValueError,'连接中断'):
                self.send(r)
            self.assertEqual(self.api.received,b'unit')
            with self.assertRaisesRegex(ValueError,'已尝试'):
                self.cancel(r)
            self.api.crash_at_bytes = len(MOVIE)
            with self.assertRaisesRegex(ValueError,'连接中断'):
                self.send(r)
            self.assertEqual(self.api.received,MOVIE)
            self.assertEqual(self.send(r)['video_id'],VIDEO)
        self.assertEqual(len(self.api.posts()),1)
        probes = [c for c in self.api.calls if c[0]=='PUT' and not c[2]]
        self.assertEqual(len(probes),2)

    def test_expired_session_never_restarts_and_reconciliation_requires_real_version(self):
        r = self.prepare()
        self.api.drop_response = True
        with self.assertRaises(remote.RemoteError):
            self.send(r)
        self.api.gone = True
        with self.assertRaisesRegex(ValueError,'原上传会话已失效'):
            self.send(r)
        local = publish._local_path(self.root,r['id'])
        local.unlink()
        with self.assertRaisesRegex(ValueError,'缺少本机'):
            self.send(r)
        args = (self.root,self.ep,self.run,r['id'],VIDEO,'在平台后台核实已上传的同版原件')
        with self.assertRaisesRegex(ValueError,'原授权文字'):
            publish.reconcile(*args)
        self.api.privacy = 'unlisted'
        with self.assertRaisesRegex(ValueError,'可见性'):
            publish.reconcile(*args,authorization=AUTHORIZATION)
        self.api.privacy = None
        result = publish.reconcile(*args,authorization=AUTHORIZATION)
        self.assertEqual(result['state'],'complete')
        self.assertIn('reconciliation_sha256',result)
        self.assertEqual(len(self.api.posts()),1)

    def test_prepared_can_cancel_revise_and_change_scope_without_releasing_active_work(self):
        p = self.package()
        with self.assertRaisesRegex(ValueError,'排期已过'):
            self.prepare(p,publish_at='2000-01-01T01:00:00Z')
        with self.assertRaisesRegex(ValueError,'private'):
            self.prepare(p,publish_at='2099-01-01T00:00:00Z',visibility='public')
        r = self.prepare(p,publish_at='2099-01-01T00:00:00Z')
        self.assertEqual(self.prepare(p,publish_at='2099-01-01T00:00:00Z'),r)
        with self.assertRaisesRegex(ValueError,'已有'):
            self.prepare(p,visibility='unlisted')
        self.cancel(r)
        new = self.prepare(p, visibility='unlisted')
        self.assertEqual(new['replaces'],r['id'])
        stages.revise_stage(self.root,self.run,'ai','改由 AI 定稿',self.ep)
        self.assertEqual(len(publish.list_requests(self.root,self.ep)['requests']),2)
        with self.assertRaisesRegex(ValueError,'定稿人'):
            self.send(new)
        self.assertFalse(self.api.calls)

    def test_changed_clearances_and_movie_block_before_account_access(self):
        p = self.package()
        r = self.prepare(p)
        self.package(required_signer='署名人')
        with self.assertRaisesRegex(ValueError,'签核'):
            self.send(r)
        self.assertFalse(self.api.calls)
        with self.assertRaisesRegex(ValueError,'签核'):
            self.prepare(self.package(required_signer='署名人',rights_required=True))
        self.cancel(r)
        signed = self.package(required_signer='署名人',rights_required=True,rights_evidence='许可-7',signoff='签字-2')
        new = self.prepare(signed)
        (self.root/signed['path']).with_name(signed['movie_file']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'成片或封面'):
            self.send(new)
        self.assertFalse(self.api.calls)

    def test_expired_schedule_never_sends_remaining_bytes_and_completed_probe_survives_deadline(self):
        r = self.prepare(publish_at='2099-01-01T00:00:00Z')
        self.api.drop_response = True
        with self.assertRaises(remote.RemoteError):
            self.send(r)
        self.api.privacy = 'public'
        from datetime import datetime, timezone
        class AfterSchedule(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2099,2,1,tzinfo=timezone.utc)
        with patch.object(publish,'datetime',AfterSchedule):
            got = self.send(r)
        self.assertEqual(got['state'],'complete')
        self.assertEqual(got['observed_visibility'],'public')
        self.assertNotIn('observed_publish_at',got)
        self.assertEqual(len(self.api.posts()),1)

    def test_explicit_initial_rejection_and_receipt_retry_do_not_upload_extra_copy(self):
        r = self.prepare()
        original = self.api.request
        def denied(method,url,*args,**kwargs):
            if method == 'POST':
                return 403, {}, {'error':{}}
            return original(method,url,*args,**kwargs)
        with patch.object(remote,'call',side_effect=denied):
            with self.assertRaisesRegex(ValueError,'HTTP 403'):
                self.send(r)
        self.assertEqual(publish.list_requests(self.root,self.ep)['requests'][0]['state'],'prepared')
        with patch.object(delivery,'record_publication',side_effect=OSError('模拟登记中断')):
            with self.assertRaises(OSError):
                self.send(r)
        self.assertEqual(publish.list_requests(self.root,self.ep)['requests'][0]['state'],'verified')
        before = list(self.api.calls)
        self.assertEqual(self.send(r)['state'],'complete')
        self.assertEqual(self.api.calls,before)

    def test_stale_public_prepared_copy_does_not_revoke_local_cancel_or_start_new_session(self):
        r = self.prepare()
        path = self.root/'分集/EP01/发布委托.yaml'
        copy = path.read_bytes()
        self.cancel(r)
        path.write_bytes(copy)
        with self.assertRaisesRegex(ValueError,'撤销'):
            self.send(r)
        self.assertFalse(self.api.calls)

    def test_channel_alias_does_not_remove_rights_or_signer(self):
        ready = self.package()
        request = self.prepare(ready)
        def named(channel, **kw):
            return delivery.prepare(self.root,self.ep,self.run,self.review_id,channel,'片名','说明','human',**kw)
        named('YouTube:'+CHANNEL, required_signer='甲', rights_required=True)
        self.assertEqual(named(CHANNEL)['status'], 'awaiting_clearance')
        self.package()  # 另一份通用资料不能清除具体频道条件。
        with self.assertRaisesRegex(ValueError, '签核'):
            self.send(request)
        with self.assertRaisesRegex(ValueError, '具体频道'):
            delivery.record_publication(self.root,self.ep,self.run,ready['id'],'post-1','human')
        self.assertEqual(self.api.calls, [])
        named(CHANNEL, signoff='甲确认', rights_evidence='许可一')
        with self.assertRaisesRegex(ValueError, '签核'):
            self.send(request)
        other = 'UC'+'b'*22
        self.assertEqual(publish.prepare(self.root,self.ep,self.run,ready['id'],other,'private',
                                         AUTHORIZATION,'human')['state'],'prepared')

    def test_actual_handed_in_versions_need_item_approval_before_downstream_use(self):
        seven = project.open_record(self.root,self.ep)['stage_runs'][0]['run_id']
        def handin(run, key, path):
            stages.revise_stage(self.root,run,'collaborative','分项另行确认',self.ep,'我交回','AI 核对','human','交原件')
            base = (self.root,self.ep,run)
            work_items.update(*base,'assign',key,'human',description='审查原件')
            work_items.update(*base,'decide',key,'human',kind='work',decided_by='ai',reply='该项由 AI 定稿')
            work_items.update(*base,'finish',key,'human',artifact=path)
            return lambda: work_items.update(*base,'approve',key,'ai',artifact=path)
        approve_movie = handin(seven,'movie',self.name)
        with self.assertRaisesRegex(ValueError,'分项定稿'):
            self.package()
        approve_movie()
        package = self.package()
        request = self.prepare(package)
        approve_package = handin(self.run,'channel',package['path'])
        with self.assertRaisesRegex(ValueError,'分项定稿'):
            self.send(request)
        with self.assertRaisesRegex(ValueError,'分项定稿'):
            delivery.record_publication(self.root,self.ep,self.run,package['id'],'post-1','human')
        self.assertFalse(self.api.calls)
        approve_package()
        self.assertEqual(self.send(request)['state'],'complete')

    def test_copy_has_no_upload_authority_and_interrupted_reconciliation_cannot_post(self):
        p = self.package()
        r = self.prepare(p)
        copied = self.root.parent/'复制目录'
        shutil.copytree(self.root,copied)
        with self.assertRaisesRegex(ValueError,'原设备'):
            publish.send(copied,self.ep,self.run,r['id'])
        with self.assertRaisesRegex(ValueError,'原设备'):
            publish.cancel(copied,self.ep,self.run,r['id'])
        self.assertFalse(self.api.calls)
        self.api.resource = publish._metadata(p,r)
        args = (self.root,self.ep,self.run,r['id'],VIDEO,'已比对同一份成片')
        with patch.object(publish,'_record_video',side_effect=OSError('中断')):
            with self.assertRaises(OSError):
                publish.reconcile(*args)
        with self.assertRaisesRegex(ValueError,'同一视频'):
            self.send(r)
        with self.assertRaises(ValueError):
            self.cancel(r)
        self.assertEqual(publish.reconcile(*args)['state'],'complete')
        self.assertFalse(self.api.posts())

    def test_interruption_before_request_and_after_receipt(self):
        r = self.prepare()
        save_local = publish._save_local
        def stopped(path, data):
            if data.get('started'):
                raise OSError('尚未发请求')
            save_local(path,data)
        with patch.object(publish,'_save_local',side_effect=stopped), self.assertRaises(OSError):
            self.send(r)
        self.assertFalse(self.api.posts())
        save = publish._save
        def after_receipt(path, ledger):
            if ledger['requests'][0]['state']=='complete':
                raise OSError('回执已入账')
            save(path,ledger)
        with patch.object(publish,'_save',side_effect=after_receipt), self.assertRaises(OSError):
            self.send(r)
        self.assertEqual(len(self.api.posts()),1)
        calls = list(self.api.calls)
        stages.revise_stage(self.root,self.run,'ai','后续换人',self.ep)
        archive = record_pack.pack_project(self.root)
        moved = self.root.parent/'已交接'
        record_pack.restore_project(moved,self.root/archive['path'])
        got = publish.send(moved,self.ep,self.run,r['id'])
        self.assertEqual(got['state'],'complete')
        self.assertEqual(self.api.calls,calls)

    def test_lost_initial_session_requires_cancellation_before_new_authorization(self):
        r = self.prepare()
        def fail(method,url,*args,**kw):
            reply = self.api.request(method,url,*args,**kw)
            if method == 'POST':
                raise remote.RemoteError('初始化中断')
            return reply
        with patch.object(remote,'call',side_effect=fail), self.assertRaisesRegex(ValueError,'初始化中断'):
            self.send(r)
        with self.assertRaisesRegex(ValueError,'取消原委托'):
            self.send(r)
        self.assertEqual(len(self.api.posts()),1)
        self.assertFalse(self.api.received)
        self.cancel(r)
        replacement = self.prepare()
        self.assertEqual(replacement['replaces'],r['id'])
        self.assertEqual(self.send(replacement)['state'],'complete')

    def _lost_cover(self):
        cover = '分集/EP01/交付/封面.png'
        (self.root/cover).write_bytes(b'cover')
        r = self.prepare(self.package(cover=cover))
        def drop(method,url,*args,**kw):
            reply = self.api.request(method,url,*args,**kw)
            if '/thumbnails/set' in url:
                raise remote.RemoteError('封面已送，回执丢失')
            return reply
        with patch.object(remote,'call',side_effect=drop), self.assertRaisesRegex(ValueError,'回执丢失'):
            self.send(r)
        with self.assertRaisesRegex(ValueError,'retry-cover'):
            self.send(r)
        self.assertEqual(len(self.api.posts('set')),1)
        return r

    def test_lost_cover_requires_explicit_retry(self):
        r = self._lost_cover()
        got = publish.send(self.root,self.ep,self.run,r['id'],retry_cover=True)
        self.assertEqual(got['state'],'complete')
        self.assertEqual(len(self.api.posts()),1)
        self.assertEqual(len(self.api.posts('set')),2)

    def test_moved_reconciliation_is_read_only_on_platform_even_for_cover(self):
        r = self._lost_cover()
        publish._local_path(self.root,r['id']).unlink()
        args = (self.root,self.ep,self.run,r['id'],VIDEO,'已回看实际视频，并逐项核对同版封面')
        with self.assertRaisesRegex(ValueError,'cover-confirmed'):
            publish.reconcile(*args,authorization=AUTHORIZATION)
        with self.assertRaisesRegex(ValueError,'原设备'):
            self.send(r)
        got = publish.reconcile(*args,authorization=AUTHORIZATION,cover_confirmed=True)
        self.assertEqual(got['state'],'complete')
        self.assertTrue(got['cover_uploaded'])
        self.assertEqual(len(self.api.posts()),1)
        self.assertEqual(len(self.api.posts('set')),1)

    def test_closed_round_reconcile_after_restore_requires_original_files(self):
        p = self.package()
        r = self.prepare(p)
        self.api.drop_response = True
        with self.assertRaises(remote.RemoteError):
            self.send(r)
        stages.finish_stage(self.root,self.run,p['path'],self.ep,'human')
        archive = record_pack.pack_project(self.root)
        moved = self.root.parent/'新设备'
        record_pack.restore_project(moved,self.root/archive['path'])
        args = (moved,self.ep,self.run,r['id'],VIDEO,'已在频道核对同版上传原件')
        calls = list(self.api.calls)
        with self.assertRaisesRegex(ValueError,'尚未放回'):
            publish.reconcile(*args,authorization=AUTHORIZATION)
        self.assertEqual(self.api.calls,calls)
        original = moved/self.name
        original.parent.mkdir(parents=True)
        original.write_bytes(b'another version')
        with self.assertRaisesRegex(ValueError,'换版'):
            publish.reconcile(*args,authorization=AUTHORIZATION)
        self.assertEqual(self.api.calls,calls)
        original.write_bytes(MOVIE)
        got = publish.reconcile(*args,authorization=AUTHORIZATION)
        self.assertEqual(got['state'],'complete')
        self.assertEqual((moved/p['path']).read_bytes(),(self.root/p['path']).read_bytes())
        self.assertTrue(all(method=='GET' for method,_,_ in self.api.calls[len(calls):]))
        self.assertEqual(project.open_record(moved,self.ep)['stage_runs'][-1]['status'],'已完成')
        with self.assertRaises(ValueError):
            delivery.record_publication(moved,self.ep,self.run,p['id'],'new-post','human')

    def test_protected_token_source_and_cli(self):
        from muxia.cli import _parser
        from subprocess import CompletedProcess
        args = _parser().parse_args(['publish','send',str(self.root),'--episode',self.ep,'--run',self.run,
                                     '--request','1'*64,'--gcloud'])
        self.assertTrue(args.gcloud)
        result = CompletedProcess([],0,stdout=(self.api.token+'\n').encode())
        with patch.object(publish.subprocess,'run',return_value=result) as call:
            self.assertEqual(publish._authorization_headers(None, True),{'Authorization':'Bearer '+self.api.token})
            self.assertEqual(call.call_args.args[0],['gcloud','auth','print-access-token','--quiet'])
            with self.assertRaises(ValueError):
                publish._authorization_headers('MY_TOKEN',True)
        with self.assertRaisesRegex(ValueError,'地址'):
            publish._session('https://unrelated.example/upload/youtube/v3/videos?upload_id=wrong')
