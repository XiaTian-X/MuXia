"""离线送出许可、失联后对账和生成结果的真实登记。"""
from concurrent.futures import ThreadPoolExecutor
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import wave

from muxia import jobs, media, project, stages, storage, views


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
        second=self.prepare('K02',permit='允许另做一次对照稿，零费用。',budget='零费用')
        self.send(second['request_id'])
        with self.assertRaisesRegex(ValueError,'不能绑定'):
            self.reply(second['request_id'],'accepted','误抄成前一单','O-1')
        with self.assertRaises(ValueError):
            self.reply(second['request_id'],'accepted','带凭据的链接','https://local/?key=private')
        with self.assertRaises(ValueError):
            self.prepare('K03',permit='api_key=secret-test-value')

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
