"""虚构作品和平台回执，覆盖两个生成入口，不使用网络、云 CLI 或真实媒体。"""
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from muxia import asset_review, creative, generation, jobs, media, project, record_pack, remote, stages


class Generation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()/'测试'
        self.config = self.root.parent/'adapter.yaml'
        project.init_project(self.root)
        project.add_episode(self.root,'EP01')
        self.video = {'id':'V01','kind':'video','target':{'mode':'generic'},'prompt_text':'一枚钥匙落在桌上。'}
        self.task_path = self.root/'分集/EP01/提示词/创作任务.yaml'
        self.task_path.parent.mkdir()
        self.task_path.write_bytes(project._record_bytes({'tasks':[self.video]}))
        def stage(number):
            run = stages.open_stage(self.root,number,'EP01')['run_id']
            stages.answer_stage(self.root,run,'human','我来核对这一版','EP01')
            return run
        self.four = stage('04')
        paper = creative.export_sheet(self.root,'EP01',self.four,'V01')
        self.sha = paper['sha256']
        creative.adopt(self.root,'EP01',self.four,'V01',self.sha,'human')
        self.five = stage('05')
        self.cfg = {'provider':'replicate','account':'studio','platform':'测试台','entry':'API',
                    'kind':'video','model':'example/station','extension':'mp4','token_env':'TEST_TOKEN'}

    def prepare(self,operation='generate',*,count_only=True,**options):
        self.config.write_bytes(project._record_bytes(self.cfg))
        job = jobs.prepare(self.root,'EP01',self.five,'video','V01',self.sha,'测试台','API',operation,'一次',
                           '我授权测试账号以这份文字执行一次',adapter=self.config,count_only=count_only,**options)
        return self.root,'EP01',self.five,job['request_id'],self.config

    def test_replicate_uncertain_never_duplicates_and_recovery(self):
        args = self.prepare()
        with patch.object(remote,'bearer',return_value={}), patch.object(remote,'call',side_effect=[
                (200,{}, {'username':'studio'}), remote.RemoteError('断线')]) as transport:
            with self.assertRaisesRegex(ValueError,'断线'):
                generation.send(*args)
            self.assertEqual(generation.send(*args)['status'],'awaiting_receipt')
            with self.assertRaisesRegex(ValueError,'对账|核对'):
                generation.send(*args,resume=True)
            self.assertEqual(transport.call_count,2)
            self.assertEqual(transport.call_args.args[-1],{'input':{'prompt':'一枚钥匙落在桌上。'}})
        jobs.reconcile(*args[:4],'accepted','查到原订单','order1')
        prediction = {'id':'order1','model':'example/station','status':'succeeded',
                      'output':'https://example.replicate.delivery/synthetic.mp4'}
        for reply in (prediction,{**prediction,'input':{'prompt':'另一部作品的台词'}}):
            with self.subTest(reply=reply), patch.object(remote,'bearer',return_value={}), \
                 patch.object(remote,'call',side_effect=[(200,{},{'username':'studio'}),(200,{},reply)]), \
                 patch.object(remote,'download') as download, self.assertRaisesRegex(ValueError,'输入'):
                generation.collect(*args,'M01','v1')
            download.assert_not_called()
        replies = [(200,{}, {'username':'studio'}),(200,{}, {**prediction,'input':{'prompt':self.video['prompt_text']}})]
        with patch.object(remote,'bearer',return_value={}),patch.object(remote,'call',side_effect=replies), \
             patch.object(remote,'download',side_effect=lambda url,hosts,path,**kw:path.write_bytes(b'fixture')), \
             patch.object(media,'_probe',return_value={'streams':['video'],'duration_ms':1000,'streams_ms':{'video':1000}}):
            self.assertEqual(generation.collect(*args,'M01','v1')['status'],'recovered')
        self.assertEqual(generation.collect(*args,'M01','v1')['status'],'recovered')

    def aws(self):
        self.cfg = {**self.cfg,'provider':'aws-nova','account':'000000000000','model':'amazon.nova-reel-v1:1',
                    'profile':'studio','region':'us-east-1','s3_uri':'s3://example-output/videos'}
        del self.cfg['token_env']

    def review(self,verdict):
        path = creative.sheet_path('EP01','video','V01',self.sha)
        stages.review_artifact(self.root,'EP01',self.four,path,'V01','human',verdict,'核对这份工单')

    def test_aws_idempotent_payload_and_quota(self):
        self.aws()
        args = self.prepare()
        invocations = []
        rid = 'abcdefghijkl'
        def cli(cfg,*command):
            if command[0] == 'sts':
                return {'Account':cfg['account']}
            if command[1] == 'get-async-invoke':
                return {'invocationArn':generation._arn(cfg,rid),'modelArn':'foundation-model/'+cfg['model'],
                        'clientRequestToken':args[3],'status':'Completed'}
            import json
            payload = json.loads(Path(command[-1][7:]).read_bytes())
            invocations.append(payload)
            if len(invocations) == 1:
                raise remote.RemoteError('断线')
            return {'invocationArn':generation._arn(cfg,rid)}
        with patch.object(generation,'_aws',side_effect=cli):
            with self.assertRaisesRegex(ValueError,'断线'):
                generation.send(*args)
            self.review('revise')
            with self.assertRaisesRegex(ValueError,'待核|返工'):
                generation.send(*args,resume=True)
            self.review('approve')
            copy = self.root.parent/'迁出副本'
            shutil.copytree(self.root,copy)
            with self.assertRaisesRegex(ValueError,'原作品目录'):
                generation.send(copy,*args[1:],resume=True)
            self.assertEqual(generation.send(*args,resume=True)['status'],'accepted')
            self.assertEqual(generation.poll(*args)['platform_status'],'succeeded')
        self.assertEqual(invocations,[invocations[0],invocations[0]])
        self.assertEqual(invocations[0]['clientRequestToken'],args[3])
        self.assertEqual(invocations[0]['modelInput']['textToVideoParams']['text'],self.video['prompt_text'])

    def test_no_initial_submission_on_resume_or_unconfirmed_cost(self):
        for provider in ('replicate','aws-nova'):
            if provider == 'aws-nova':
                self.aws()
                # 每种账号使用一份明确独立的测试授权。
                self.config.write_bytes(project._record_bytes(self.cfg))
                job = jobs.prepare(self.root,'EP01',self.five,'video','V01',self.sha,'测试台','API','generate',
                                   '先准备 AWS 的任务','另行核对 AWS 报价',key='K02',adapter=self.config)
                args = self.root,'EP01',self.five,job['request_id'],self.config
            else:
                args = self.prepare(count_only=False)
            with self.subTest(provider=provider),patch.object(generation,'_auth') as auth:
                with self.assertRaisesRegex(ValueError,'resume'):
                    generation.send(*args,resume=True)
                with self.assertRaisesRegex(ValueError,'count-only'):
                    generation.send(*args)
                auth.assert_not_called()

    def test_review_after_adoption_blocks_submission_and_same_grant_binds_model(self):
        args = self.prepare()
        self.review('pending')
        with patch.object(generation,'_auth') as auth, self.assertRaisesRegex(ValueError,'待核'):
            generation.send(*args)
        auth.assert_not_called()
        self.review('approve')
        self.cfg['model'] = 'example/another'
        with self.assertRaisesRegex(ValueError,'授权'):
            self.prepare(key='K02')
        self.cfg['model'] = 'example/station'
        self.config.write_bytes(project._record_bytes(self.cfg))
        with patch.object(remote,'bearer',return_value={}),patch.object(remote,'call',side_effect=[
                (200,{},{'username':'studio'}),(201,{},{'id':'order4'})]):
            self.assertEqual(generation.send(*args)['status'],'accepted')

    def test_restored_prepared_job_is_read_only_until_separately_authorized(self):
        args = self.prepare()
        archive = record_pack.pack_project(self.root)
        restored = self.root.parent/'换机'
        record_pack.restore_project(restored,self.root/archive['path'])
        self.assertFalse(jobs.describe(restored,'EP01')['grants'][0]['local_permit'])
        jobs.cancel(*args[:4],grant_wide=True)
        with patch.object(generation,'_auth') as auth, self.assertRaisesRegex(ValueError,'原机'):
            generation.send(restored,*args[1:])
        auth.assert_not_called()
        new = jobs.prepare(restored,'EP01',self.five,'video','V01',self.sha,'测试台','API','generate',
                           None,'原设备已撤回，我重新授权在新设备只发一次',key='K02',count_only=True,adapter=self.config)
        with patch.object(remote,'bearer',return_value={}),patch.object(remote,'call',side_effect=[
                (200,{},{'username':'studio'}),(201,{},{'id':'new-order'})]):
            result = generation.send(restored,'EP01',self.five,new['request_id'],self.config)
        self.assertEqual(result['status'],'accepted')

    def test_review_is_rechecked_after_account_lookup_before_dispatch(self):
        args = self.prepare()
        def account(*params):
            self.assertEqual(params[0],'GET')
            self.review('revise')
            return 200,{}, {'username':'studio'}
        with patch.object(remote,'bearer',return_value={}),patch.object(remote,'call',side_effect=account), \
             self.assertRaisesRegex(ValueError,'待核|返工'):
            generation.send(*args)
        self.assertEqual(jobs.describe(self.root,'EP01')['grants'][0]['used_requests'],0)

    def test_network_loss_keeps_cost_reserved_and_revocation_stops_aws_retry(self):
        self.aws()
        args = self.prepare(count_only=False,limit='2.5',unit='USD',ceiling='1.75',basis='测试价目上界')
        with patch.object(generation,'_aws',side_effect=[{'Account':self.cfg['account']},remote.RemoteError('断线')]):
            with self.assertRaisesRegex(ValueError,'断线'):
                generation.send(*args)
        self.assertEqual(jobs.describe(self.root,'EP01')['grants'][0]['reserved'],'1.75')
        jobs.cancel(*args[:4],grant_wide=True)
        with patch.object(generation,'_auth') as auth, self.assertRaisesRegex(ValueError,'撤回'):
            generation.send(*args,resume=True)
        auth.assert_not_called()
        jobs.settle(*args[:4],'1.2','USD','平台月结单实际收费')
        summary = jobs.describe(self.root,'EP01')['grants'][0]
        self.assertEqual((summary['used_requests'],summary['reserved'],summary['actual']),(1,'0','1.2'))

    def test_wrong_account_configuration_or_stale_prompt_does_not_dispatch(self):
        args = self.prepare()
        with patch.object(remote,'bearer',return_value={}),patch.object(remote,'call',return_value=(200,{},{'username':'other'})) as client:
            with self.assertRaisesRegex(ValueError,'账号'):
                generation.send(*args)
            self.assertEqual(client.call_count,1)
        self.config.write_bytes(project._record_bytes({**self.cfg,'account':'other'}))
        with self.assertRaisesRegex(ValueError,'配置'):
            generation.send(*args)
        self.config.write_bytes(project._record_bytes(self.cfg))
        self.task_path.write_bytes(project._record_bytes({'tasks':[{**self.video,'parameters':{'seed':1}}]}))
        with self.assertRaisesRegex(ValueError,'改版'):
            generation.send(*args)
        self.assertEqual(jobs.list_jobs(self.root,'EP01')['jobs'][0]['status'],'prepared')

    def test_pinned_version_is_checked_before_dispatch_and_named_in_request(self):
        version = 'a'*64
        self.cfg['version'] = version
        args = self.prepare()
        auth = (200,{}, {'username':'studio'})
        with patch.object(remote,'bearer',return_value={}), patch.object(remote,'call',side_effect=[
                auth,(200,{}, {'id':'b'*64})]) as calls:
            with self.assertRaisesRegex(ValueError,'核实'):
                generation.send(*args)
            self.assertTrue(calls.call_args.args[1].endswith('/models/example/station/versions/'+version))
        self.assertEqual(jobs.list_jobs(self.root,'EP01')['jobs'][0]['status'],'prepared')
        with patch.object(remote,'bearer',return_value={}), patch.object(remote,'call',side_effect=[
                auth,(200,{}, {'id':version}),(201,{}, {'id':'p1','model':self.cfg['model'],'version':version}),
                auth,(200,{}, {'id':'p1','model':self.cfg['model'],'version':version,'status':'processing'})]) as calls:
            result = generation.send(*args)
            self.assertEqual(result['events'][-1]['receipt_source'],'provider_response')
            self.assertEqual(calls.call_args.args[-1]['version'],'example/station:'+version)
            self.assertEqual(generation.poll(*args)['platform_status'],'processing')

    def test_one_authorized_image_keeps_two_distinct_reference_slots(self):
        image = self.root/'分集/EP01/素材/参考.png'
        image.parent.mkdir()
        image.write_bytes(b'fictional-reference')
        with patch.object(media,'_probe',return_value={'streams':['image']}):
            media.register(self.root,'EP01',self.five,'I1','v1',image.relative_to(self.root).as_posix(),'capture')
        reference = {'asset':'I1','version':'v1','status':'registered'}
        task = {**self.video,'references':[{**reference,'role':'first_frame'},{**reference,'role':'last_frame'}],
                'parameters':{'max_tokens':80}}
        self.task_path.write_bytes(project._record_bytes({'tasks':[task]}))
        paper = creative.export_sheet(self.root,'EP01',self.four,'V01')
        self.sha = paper['sha256']
        creative.adopt(self.root,'EP01',self.four,'V01',self.sha,'human')
        self.cfg['reference_fields'] = ['start_image','end_image']
        args = self.prepare('upload_and_generate')
        self.assertEqual(len(jobs.list_jobs(self.root,'EP01')['jobs'][0]['inputs']),1)
        with patch.object(remote,'bearer',return_value={}), patch.object(remote,'call',side_effect=[
                (200,{},{'username':'studio'}),(201,{},{'id':'output01'})]) as calls:
            self.assertEqual(generation.send(*args)['status'],'accepted')
        payload = calls.call_args.args[-1]['input']
        self.assertEqual(payload['max_tokens'],80)
        self.assertEqual(payload['start_image'],payload['end_image'])
        self.assertTrue(payload['start_image'].startswith('data:image/png;base64,'))

        result = image.with_name('成片段.mp4')
        result.write_bytes(b'generated')
        origin = jobs.list_jobs(self.root,'EP01')['jobs'][0]['origin']
        with patch.object(media,'_probe',return_value={'streams':['video'],'duration_ms':1000}):
            media.register(self.root,'EP01',self.five,'V','v1',result.relative_to(self.root).as_posix(),
                           'generated',origin=origin)
        jobs.recover(*args[:4],'V','v1')
        key = ('V','v1')
        def problems():
            assets, choices = media._indexes(self.root,'EP01',media._ledger(self.root,'EP01'))
            return media.source_issues(assets,choices,root=self.root,episode='EP01',targets=[key])
        self.assertNotIn(key,problems())
        relative = image.relative_to(self.root).as_posix()
        stages.review_artifact(self.root,'EP01',self.five,relative,'首帧','human','revise','需改画面')
        self.assertIn(key,problems())
        stages.review_artifact(self.root,'EP01',self.five,relative,'首帧','human','approve','已复核')
        self.assertNotIn(key,problems())
        for verdict, held in [('reject',True),('usable',False)]:
            asset_review.review(self.root,'EP01',self.five,verdict,'I1','v1','image',media._digest(image),
                                'human','human',verdict,'核对上传原件')
            self.assertEqual(key in problems(),held)

    def test_register_before_interruption_can_finish_after_remote_expiry(self):
        args = self.prepare()
        reply = {'id':'p1','model':'example/station','status':'succeeded','output':'https://replicate.delivery/fixture'}
        with patch.object(remote,'bearer',return_value={}), patch.object(remote,'call',side_effect=[
                (200,{},{'username':'studio'}),(201,{},reply),
                (200,{},{'username':'studio'}),(200,{},reply)]), \
             patch.object(remote,'download',side_effect=lambda url,hosts,path,**kw:path.write_bytes(b'fixture')), \
             patch.object(media,'_probe',return_value={'streams':['video'],'duration_ms':1000}):
            generation.send(*args)
            with patch.object(jobs,'_recover',side_effect=OSError('写回收单前中断')), self.assertRaises(OSError):
                generation.collect(*args,'M01','v1')
        with patch.object(remote,'call',side_effect=AssertionError('不应再访问已过期的远端文件')):
            with self.assertRaisesRegex(ValueError,'沿用'):
                generation.collect(*args,'OTHER','v1')
            self.assertEqual(generation.collect(*args,'M01','v1')['status'],'recovered')

    def test_same_receipt_is_scoped_by_provider_account(self):
        args = self.prepare()
        with patch.object(remote,'bearer',return_value={}), patch.object(remote,'call',side_effect=[
                (200,{},{'username':'studio'}),(201,{},{'id':'p1'})]):
            first = generation.send(*args)
        ledger = jobs.list_jobs(self.root,'EP01')
        second = {**first,'key':'K02','grant':{**first['grant'],'id':'G02','authorization_sha256':'1'*64},
                  'platform':'另一个显示名'}
        second['request_id'] = jobs._identity(ledger,second)
        ledger['jobs'].append(second)
        with self.assertRaisesRegex(ValueError,'不能绑定'):
            jobs.validate_ledger(ledger,'EP01')
        second.update(platform=first['platform'],executor={**first['executor'],'account':'studio-b'})
        second['request_id'] = jobs._identity(ledger,second)
        jobs.validate_ledger(ledger,'EP01')

    def test_explicit_model_fields_and_trusted_output(self):
        cfg = {**self.cfg,'kind':'voice','prompt_field':'text'}
        task = {'target':{'mode':'generic'},'parameters':{'speed':1},'lines':[{'line':'L1','speaker':'兰',
                'text':'回来了。','directions':[],'performance':'轻声'}]}
        with self.assertRaisesRegex(ValueError,'instructions_field'):
            generation._payload(task,cfg,[])
        payload,line = generation._payload(task,{**cfg,'instructions_field':'direction'},[])
        self.assertEqual((payload,line),({'text':'回来了。','direction':'轻声','speed':1},'L1'))
        for key in ('access_token','apiKey','clientSecret','password','hf_token'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,'公开设置'):
                generation._payload({**task,'parameters':{key:'x'}},cfg,[])
        with self.assertRaisesRegex(ValueError,'地址'):
            remote.safe_url('https://evil.example/file',('replicate.delivery',),subdomains=True)

    def test_bad_download_leaves_no_registered_video_and_corrected_retry_can_finish(self):
        args = self.prepare()
        reply = {'id':'video1','model':'example/station','status':'succeeded','output':'https://replicate.delivery/fixture'}
        responses = [(200,{},{'username':'studio'}),(201,{},reply)] + [(200,{},{'username':'studio'}),(200,{},reply)]*2
        data = iter([b'wrong audio', b'correct video'])
        def download(url,hosts,path,**kwargs):
            path.write_bytes(next(data))
        with patch.object(remote,'bearer',return_value={}), patch.object(remote,'call',side_effect=responses), \
                patch.object(remote,'download',side_effect=download), patch.object(media,'_probe',side_effect=[
                    {'streams':['audio'],'duration_ms':1000}, {'streams':['video'],'duration_ms':1000}]):
            generation.send(*args)
            with self.assertRaisesRegex(ValueError,'video'):
                generation.collect(*args,'M','v1')
            self.assertEqual(media._ledger(self.root,'EP01')['assets'],[])
            self.assertEqual(generation.collect(*args,'M','v1')['status'],'recovered')

    def test_collect_without_accepted_order_does_not_contact_provider(self):
        args = self.prepare()
        with patch.object(generation,'_auth') as auth:
            with self.assertRaises(ValueError):
                generation.collect(*args,'C','v1')
            jobs.cancel(*args[:4])
            with self.assertRaises(ValueError):
                generation.collect(*args,'C','v1')
            auth.assert_not_called()

    def test_audio_cover_is_not_a_video_track(self):
        from types import SimpleNamespace
        import json
        from muxia import render
        cover = {'codec_type':'video','duration':'12','disposition':{'attached_pic':1}}
        audio = {'codec_type':'audio','duration':'12'}
        video = {'codec_type':'video','duration':'4','disposition':{'attached_pic':0}}
        def probe(streams):
            payload = json.dumps({'format':{'format_name':'mp4'},'streams':streams})
            with patch.object(media.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=payload)) as cmd:
                result = media._probe(Path('sample.mp4'))
                self.assertIn('attached_pic',str(cmd.call_args.args[0]))
                return result
        self.assertEqual(probe([cover,audio])['streams'],['audio'])
        self.assertEqual(probe([cover,audio,video])['streams_ms']['video'],4000)
        row = dict(stream='video',source_in_ms=0,source_out_ms=1000,timeline_ms=0)
        command = render._command([(row,Path('fixture.mp4'))],Path('out.mp4'),64,48,25,1000)
        self.assertIn('[0:V:0]',command[command.index('-filter_complex')+1])

    def test_local_file_at_expected_path_cannot_replace_provider_reconciliation(self):
        args = self.prepare()
        with patch.object(remote,'bearer',return_value={}), patch.object(remote,'call',side_effect=[
                (200,{},{'username':'studio'}), remote.RemoteError('断线')]):
            with self.assertRaises(remote.RemoteError):
                generation.send(*args)
        job = jobs.reconcile(*args[:4],'accepted','补登待核对的回执','manual-1')
        rel = f'分集/EP01/素材/生成/{args[3]}/output.mp4'
        path = self.root/rel
        path.parent.mkdir(parents=True)
        path.write_bytes(b'manual candidate')
        with patch.object(media,'_probe',return_value={'streams':['video'],'duration_ms':1000}):
            media.register(self.root,'EP01',self.five,'M','v1',rel,'generated',origin=job['origin'])
        other = {'id':'manual-1','model':'example/station','status':'succeeded','input':{'prompt':'不同的输入'}}
        with patch.object(remote,'bearer',return_value={}), patch.object(remote,'call',side_effect=[
                (200,{},{'username':'studio'}), (200,{},other)]), self.assertRaisesRegex(ValueError,'输入'):
            generation.collect(*args,'M','v1')
        self.assertEqual(path.read_bytes(),b'manual candidate')
        self.assertEqual(jobs.list_jobs(self.root,'EP01')['jobs'][0]['status'],'accepted')
