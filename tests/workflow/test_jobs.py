"""离线送出许可、失联后对账和生成结果的真实登记。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import wave

from muxia import cli, jobs, media, project, stages, storage, views


class GeneratedJobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/'失联恢复'
        self.ep = 'EP01'
        project.init_project(self.root)
        project.add_episode(self.root,self.ep)
        self.folder = self.root/'分集'/self.ep
        self.script = self.folder/'剧本.fountain'
        self.script.write_text('[[line:L1]]\n@兰\n旧站房。\n',encoding='utf-8')
        (self.folder/'提示词').mkdir()
        (self.folder/'提示词/语音任务.yaml').write_text(
            'tasks: [{id: A01, target: {mode: generic}, lines: [{line: L1}]}]',encoding='utf-8')
        four = self.begin('04')
        result = views.export_sheet(self.root,four,'voice',self.ep,task_id='A01')
        self.sha = result['sha256']
        stages.adopt_voice(self.root,self.ep,four,'A01',self.sha,'human')
        self.run = stages.open_stage(self.root,'05',self.ep)['run_id']
        self.permit = '允许用这版旁白在测试配音台网页生成一次，上限两个积分。'

    def begin(self,stage):
        r=stages.open_stage(self.root,stage,self.ep)['run_id']
        stages.answer_stage(self.root,r,'human','本阶段的采用由我定。',self.ep)
        return r

    def answer(self):
        stages.answer_stage(self.root,self.run,'human','原片我收，外部提交按单项另行授权。',self.ep)

    def prepare(self,key='K01',permit=None,**changes):
        args=dict(kind='voice',task='A01',sha256=self.sha,platform='测试配音台',entry='网页',
                  operation='generate',budget='至多2积分',authorization=self.permit if permit is None else permit,key=key)
        if not changes.get('count_only') and 'limit' not in changes:
            args.update(limit='2',unit='积分',ceiling='2',basis='测试台本次至多收取两个积分')
        return jobs.prepare(self.root,self.ep,self.run,**(args|changes))

    def send(self,req):
        return jobs.dispatch(self.root,self.ep,self.run,req)

    def reply(self,req,outcome,evidence,remote=None):
        return jobs.reconcile(self.root,self.ep,self.run,req,outcome,evidence,remote)

    def test_public_entry_url_can_travel_without_private_session_parameters(self):
        self.answer()
        entry = 'https://example.org/studio'
        self.assertEqual(self.prepare(entry=entry)['entry'], entry)
        for private in (entry + '?token=private', 'file:///private/input', 'http://127.0.0.1/studio'):
            with self.assertRaises(ValueError):
                self.prepare('K02', permit='使用本次约定的入口', entry=private)

    def test_one_dispatch_and_lookup_after_lost_response(self):
        with self.assertRaises(ValueError):
            self.prepare()
        self.answer()
        with self.assertRaises(ValueError):
            self.prepare(permit=' ')
        a=self.prepare()
        self.assertEqual(a,self.prepare())
        req=a['request_id']
        with ThreadPoolExecutor(max_workers=3) as executor:
            allowed=list(executor.map(lambda _:self.send(req)['send_now'],range(3)))
        self.assertEqual(sorted(allowed),[False,False,True])
        self.reply(req,'unknown','网页超时，费用页仍待核。')
        self.assertFalse(self.send(req)['send_now'])
        second=self.prepare('K02')
        with self.assertRaisesRegex(ValueError,'待核'):
            self.send(second['request_id'])
        accepted=self.reply(req,'accepted','订单列表中找到首单。','ORD-1')
        self.assertEqual(accepted,self.reply(req,'accepted','订单列表中找到首单。','ORD-1'))
        self.assertFalse(self.send(req)['send_now'])
        with self.assertRaisesRegex(ValueError,'次数'):
            self.send(second['request_id'])
        with self.assertRaises(ValueError):
            self.reply(req,'accepted','出现另一个订单。','ORD-2')
        self.assertEqual(jobs.list_jobs(self.root,self.ep)['jobs'][0],accepted)

    def test_failure_and_changed_material_do_not_resend(self):
        self.answer()
        original=self.prepare();req=original['request_id']
        with self.assertRaises(ValueError):
            self.prepare(entry='另一个入口')
        self.send(req);self.reply(req,'failed','平台明确显示拒绝，本次未执行。')
        self.assertFalse(self.send(req)['send_now'])
        new=self.prepare('K02',permit='允许在同一网页用相同版本重试一次，上限两个积分。')
        self.script.write_text(self.script.read_text().replace('旧站房。','新版词。'),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'改版'):
            self.send(new['request_id'])
        self.assertEqual(jobs.list_jobs(self.root,self.ep)['jobs'][-1]['status'],'prepared')

    def test_failed_write_never_grants_send_and_receipt_is_unique(self):
        self.answer()
        first=self.prepare()
        with patch.object(storage,'atomic_write',side_effect=OSError('写盘失败')),self.assertRaises(OSError):
            self.send(first['request_id'])
        self.assertEqual(jobs.list_jobs(self.root,self.ep)['jobs'][0]['status'],'prepared')
        self.assertTrue(self.send(first['request_id'])['send_now'])
        self.reply(first['request_id'],'accepted','实际订单','O-1')
        second=self.prepare('K02',permit='允许另做一次对照稿，零费用。',budget='零费用',
                            limit='0',unit='积分',ceiling='0',basis='测试台免费对照')
        self.send(second['request_id'])
        with self.assertRaisesRegex(ValueError,'不能绑定'):
            self.reply(second['request_id'],'accepted','误抄成前一单','O-1')
        with self.assertRaises(ValueError):
            self.reply(second['request_id'],'accepted','带凭据的链接','https://local/?key=private')
        with self.assertRaises(ValueError):
            self.prepare('K03',permit='api_key=secret-test-value')

    def test_cli_quotes_reserves_and_settles_exact_decimals(self):
        self.answer()
        def command(action,*args):
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main(['job',action,str(self.root),'--episode',self.ep,'--json',*args])
            self.assertEqual(code,0,output.getvalue())
            return json.loads(output.getvalue())['data']

        consent = '两次试音合计至多 0.30 元，这段授权原文只在本机保存'
        common = ['--run',self.run,'--task','A01','--kind','voice','--sha256',self.sha,
                  '--platform','测试台','--entry','网页','--operation','generate','--grant','G01',
                  '--max-requests','2','--limit','0.30','--unit','CNY','--authorization',consent]
        first = command('prepare',*common)['request_id']
        second = command('prepare',*common,'--key','K02','--ceiling','0.2','--basis','第二次的内部报价')['request_id']
        with self.assertRaisesRegex(ValueError,'quote'):
            self.send(first)
        one = ['--run',self.run,'--request',first]
        command('quote',*one,'--ceiling','0.25','--basis','第一次的内部报价')
        self.assertTrue(command('dispatch',*one)['send_now'])
        self.reply(first,'failed','平台显示失败，扣款尚未结清')
        with self.assertRaisesRegex(ValueError,'预留'):
            self.send(second)
        with self.assertRaisesRegex(ValueError,'单位'):
            jobs.settle(self.root,self.ep,self.run,first,'0.10','积分','单位录错')
        invoice = ['--actual','0.10','--unit','CNY','--evidence','账单内部编号甲']
        settled = command('settle',*one,*invoice)
        self.assertEqual(command('settle',*one,*invoice),settled)
        with self.assertRaisesRegex(ValueError,'另一份'):
            jobs.settle(self.root,self.ep,self.run,first,'0','CNY','不同账单')
        self.assertTrue(self.send(second)['send_now'])
        report = command('list')
        totals = report['grants'][0]
        self.assertEqual((totals['used_requests'],totals['actual'],totals['reserved']),(2,'0.1','0.2'))
        public = (self.folder/'生成交接.yaml').read_text(encoding='utf-8')
        for text in (consent,'内部报价','账单内部编号甲',str(self.root)):
            self.assertNotIn(text,public)

    def test_pending_expired_and_revoked_grants(self):
        self.answer()
        pending = self.prepare(limit=None)['request_id']
        with self.assertRaisesRegex(ValueError,'count-only'):
            self.send(pending)
        expired = self.prepare('K02',permit='仅限过去的试音',count_only=True,
                               expires_at='2020-01-01T00:00:00Z')['request_id']
        with self.assertRaisesRegex(ValueError,'到期'):
            self.send(expired)
        for value in ('NaN','-0.01','1e2','0.000000001',1.1):
            with self.subTest(amount=value), self.assertRaises(ValueError):
                self.prepare('K03',permit='异常金额',limit=value,unit='CNY')
        options = dict(permit='只限制三次，同一版分别试音',count_only=True,max_requests=3)
        original = self.prepare('K04',**options)
        jobs.cancel(self.root,self.ep,self.run,original['request_id'])
        self.assertFalse(self.send(original['request_id'])['send_now'])
        self.assertEqual(self.prepare('K04',**options)['status'],'cancelled')
        active = self.prepare('K05',**options)['request_id']
        waiting = self.prepare('K06',**options)['request_id']
        self.send(active)
        with self.assertRaisesRegex(ValueError,'对账'):
            jobs.cancel(self.root,self.ep,self.run,active)
        jobs.cancel(self.root,self.ep,self.run,active,grant_wide=True)
        self.reply(active,'accepted','原在途回执仍有效','R-11')
        jobs.settle(self.root,self.ep,self.run,active,'0','CNY','实际免费')
        with self.assertRaisesRegex(ValueError,'撤回'):
            self.send(waiting)
        with self.assertRaisesRegex(ValueError,'撤回'):
            self.prepare('K07',**options)

    def test_no_reactivation_from_copies_or_old_ledger(self):
        self.answer()
        original = self.prepare()
        request = original['request_id']
        ledger = self.folder/'生成交接.yaml'
        old = ledger.read_bytes()
        copy = self.root.parent/'作品副本'
        shutil.copytree(self.root,copy)
        with self.assertRaisesRegex(ValueError,'原作品目录'):
            jobs.dispatch(copy,self.ep,self.run,request)
        shutil.rmtree(copy/'private')
        same = jobs.prepare(copy,self.ep,self.run,'voice','A01',self.sha,'测试配音台','网页','generate',
                            '至多2积分',self.permit,limit='2',unit='积分')
        self.assertEqual(same['request_id'],request)
        with self.assertRaisesRegex(ValueError,'原机'):
            jobs.dispatch(copy,self.ep,self.run,request)
        with self.assertRaisesRegex(ValueError,'原机'):
            jobs.prepare(copy,self.ep,self.run,'voice','A01',self.sha,'测试配音台','网页','generate',
                         '至多2积分',self.permit,key='K02',limit='2',unit='积分')
        jobs.cancel(self.root,self.ep,self.run,request)
        ledger.write_bytes(old)
        with self.assertRaisesRegex(ValueError,'原机凭据'):
            self.send(request)
        historical = storage.read_yaml(ledger)
        row = historical['jobs'][0]
        del row['grant'],row['quote']
        row['authorization'] = self.permit
        row['request_id'] = jobs._identity(historical,row)
        ledger.write_bytes(project._record_bytes(historical))
        self.assertEqual(jobs.list_jobs(self.root,self.ep),historical)
        with self.assertRaisesRegex(ValueError,'旧委托'):
            self.send(row['request_id'])
        with self.assertRaisesRegex(ValueError,'旧委托'):
            self.prepare('K02')

    def test_cross_episode_reservation_and_actual_overrun(self):
        self.answer()
        consent = '两集共同试音三次，合计不超过 2 积分'
        first = self.prepare(permit=consent,max_requests=3)['request_id']
        other = 'EP02'
        project.add_episode(self.root,other)
        folder = self.root/'分集'/other
        shutil.copy(self.script,folder)
        shutil.copytree(self.folder/'提示词',folder/'提示词')
        def stage(code):
            run = stages.open_stage(self.root,code,other)['run_id']
            stages.answer_stage(self.root,run,'human','我来核对。',other)
            return run
        four = stage('04')
        sha = views.export_sheet(self.root,four,'voice',other,task_id='A01')['sha256']
        stages.adopt_voice(self.root,other,four,'A01',sha,'human')
        five = stage('05')
        second = jobs.prepare(self.root,other,five,'voice','A01',sha,'测试配音台','网页','generate',
                              '至多2积分',consent,max_requests=3,limit='2',unit='积分',
                              ceiling='1.5',basis='本集核价结果')['request_id']
        pair = [(self.ep,self.run,first),(other,five,second)]
        def attempt(args):
            try:
                return jobs.dispatch(self.root,*args)['send_now']
            except ValueError as exc:
                self.assertIn('预留',str(exc))
                return False
        with ThreadPoolExecutor(max_workers=2) as executor:
            sent = list(executor.map(attempt,pair))
        self.assertEqual(sum(sent),1)
        winner,waiting = pair[sent.index(True)],pair[sent.index(False)]
        jobs.settle(self.root,*winner,'2.01','积分','实际账单超出报价')
        self.assertTrue(jobs.describe(self.root,other)['grants'][0]['ceiling_exceeded'])
        with self.assertRaisesRegex(ValueError,'单次上界'):
            jobs.dispatch(self.root,*waiting)

    def test_partial_public_and_private_writes_recover_without_duplicate_send(self):
        self.answer()
        request = self.prepare()['request_id']
        write = storage.atomic_write
        def fail_public(path,raw):
            if path.name == '生成交接.yaml':
                raise OSError('公共账本写盘中断')
            write(path,raw)
        with patch.object(storage,'atomic_write',side_effect=fail_public), self.assertRaises(OSError):
            self.send(request)
        def fail_confirm(path,raw):
            if '生成授权' in path.parts and b'pending:' not in raw:
                raise OSError('本机核销收尾中断')
            write(path,raw)
        with patch.object(storage,'atomic_write',side_effect=fail_confirm), self.assertRaises(OSError):
            self.send(request)
        self.assertFalse(self.send(request)['send_now'])
        self.reply(request,'failed','查证未到达平台')
        jobs.settle(self.root,self.ep,self.run,request,'0','积分','账单核对为零')
        self.assertEqual(jobs.describe(self.root,self.ep)['grants'][0]['reserved'],'0')

    @unittest.skipUnless(shutil.which('ffprobe'),'实际回收使用 ffprobe 核验流')
    def test_recover_actual_file_and_origin(self):
        self.answer()
        job=self.prepare();req=job['request_id'];self.send(req)
        self.reply(req,'accepted','查见工作单。','O-17')
        loc='分集/EP01/素材/生成.wav';p=self.root/loc;p.parent.mkdir()
        with wave.open(str(p),'wb') as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(8000);w.writeframes(b'\0\0'*800)
        media.register(self.root,self.ep,self.run,'W','v0',loc,'generated')
        with self.assertRaisesRegex(ValueError,'采用稿'):
            jobs.recover(self.root,self.ep,self.run,req,'W','v0')
        item=media.register(self.root,self.ep,self.run,'W','v1',loc,'generated',origin=job['origin'])
        raw=p.read_bytes();p.write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError,'原件'):
            jobs.recover(self.root,self.ep,self.run,req,'W','v1')
        p.write_bytes(raw)
        result=jobs.recover(self.root,self.ep,self.run,req,'W','v1')
        self.assertEqual(result['events'][-1]['result']['sha256'],item['sha256'])
        self.assertEqual(result,jobs.recover(self.root,self.ep,self.run,req,'W','v1'))
        p.unlink()
        self.assertEqual(jobs.list_jobs(self.root,self.ep)['jobs'][-1]['status'],'recovered')
        ledger = media._ledger(self.root,self.ep)
        ledger['assets'][-1]['source'] = 'capture'
        media._save(self.root,self.ep,'素材索引.yaml',ledger)
        with self.assertRaisesRegex(ValueError,'回收凭据'):
            jobs.list_jobs(self.root,self.ep)

    def test_receipt_cannot_be_reused_in_another_episode(self):
        self.answer()
        first = self.prepare()['request_id']
        self.send(first)
        self.reply(first,'accepted','第一集的订单','shared-001')
        other = 'EP02'
        project.add_episode(self.root,other)
        folder = self.root/'分集'/other
        shutil.copy(self.script,folder)
        shutil.copytree(self.folder/'提示词',folder/'提示词')
        def start(code):
            run = stages.open_stage(self.root,code,other)['run_id']
            stages.answer_stage(self.root,run,'human','由我核对',other)
            return run
        four, five = start('04'), start('05')
        sheet = views.export_sheet(self.root,four,'voice',other,task_id='A01')
        stages.adopt_voice(self.root,other,four,'A01',sheet['sha256'],'human')
        request = jobs.prepare(self.root,other,five,'voice','A01',sheet['sha256'],'测试配音台','网页',
                               'generate',None,'第二集单独授权一次',count_only=True)['request_id']
        jobs.dispatch(self.root,other,five,request)
        before = (folder/'生成交接.yaml').read_bytes()
        with self.assertRaisesRegex(ValueError,'不能绑定'):
            jobs.reconcile(self.root,other,five,request,'accepted','误填第一集订单','shared-001')
        self.assertEqual((folder/'生成交接.yaml').read_bytes(),before)
        jobs.reconcile(self.root,other,five,request,'accepted','第二集的订单','other-002')
        ledger = jobs.list_jobs(self.root,other)
        ledger['jobs'][0]['events'][-1]['remote_id'] = 'shared-001'
        (folder/'生成交接.yaml').write_bytes(project._record_bytes(ledger))
        with self.assertRaisesRegex(ValueError,'不能绑定'):
            project.check_project(self.root)

    def test_voice_recovery_needs_actual_audio_even_when_prompt_matches(self):
        self.answer()
        job = self.prepare()
        request = job['request_id']
        self.send(request)
        self.reply(request,'accepted','平台接单','voice-01')
        rel = '分集/EP01/素材/静帧.png'
        file = self.root/rel
        file.parent.mkdir()
        file.write_bytes(b'fixture')
        with patch.object(media,'_probe',return_value={'streams':['image']}):
            media.register(self.root,self.ep,self.run,'W','v1',rel,'generated',origin=job['origin'])
        with self.assertRaisesRegex(ValueError,'audio'):
            jobs.recover(self.root,self.ep,self.run,request,'W','v1')
        self.assertEqual(jobs.list_jobs(self.root,self.ep)['jobs'][0]['status'],'accepted')
