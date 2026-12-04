"""以一个混合制作的临时短片串联九阶段 CLI。媒体和渠道回执均为虚构。"""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from muxia import cli, delivery, media


class FullWorkflow(unittest.TestCase):
    def call(self, command, *args, episode=True, root=None):
        argv = [*command.split(), str(root or self.root)]
        if episode:
            argv.extend(['--episode', 'EP01'])
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = cli.main([*argv, *args, '--json'])
        self.assertEqual(code, 0, (argv, err.getvalue(), out.getvalue()))
        response = json.loads(out.getvalue())
        self.assertEqual(response['status'], 'ok')
        return response['data']

    def start(self, number, mode='human'):
        self.episode = number != '01'
        opened = self.call('stage open', '--stage', number, episode=self.episode)
        self.assertEqual(opened['status'], '待答')
        self.assertTrue(opened['question'])
        self.run_args = ['--run', opened['run_id']]
        options = ['--mode', mode, '--reply', '同意本轮分工']
        if mode == 'collaborative':
            options.extend(['--human-work', '拍摄与核稿', '--ai-work', '准备生成稿',
                            '--handoff', '拍摄前合看', '--final-decider', 'human'])
        result = self.call('stage answer', *self.run_args, *options, episode=self.episode)
        self.assertEqual(result['status'], '进行中')
        self.signed = [*self.run_args, '--decided-by', 'ai' if mode == 'ai' else 'human']

    def finish(self, path):
        result = self.call('stage finish', *self.signed, '--artifact', path, episode=self.episode)
        self.assertEqual(result['status'], '已完成')
        self.assertEqual(result['artifact']['sha256'], hashlib.sha256((self.root / path).read_bytes()).hexdigest())

    def write(self, name, raw):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw if isinstance(raw, bytes) else raw.encode())
        return name

    def test_mixed_episode_from_brief_to_restored_receipts(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp).resolve() / '车站'
        self.enterContext(patch.object(media, '_probe', return_value={
            'streams':['video'], 'duration_ms':1000, 'streams_ms':{'video':1000}}))
        self.enterContext(patch.object(delivery, '_technical', return_value={
            'container':'mp4', 'duration_ms':2000, 'video_codec':'h264', 'width':16,
            'height':16, 'fps':'25', 'decoded':True}))
        ep = '分集/EP01/'
        self.call('init', episode=False)
        self.start('01')
        self.finish(self.write('立项稿.yaml', 'premise: 目送列车\naudience: 旅客\nconstraints: [静音]\ntarget_duration_s: 2\n'))
        self.call('episode add')
        self.start('02', 'ai')
        self.finish(self.write(ep+'剧本.fountain', 'EXT. 车站 - DAY\n\n旅客挥手。列车离站。\n'))
        self.start('03')
        self.finish(self.write(ep+'分镜.yaml',
            'shots:\n'
            '  - {id: S1, scene: 站台, planned_duration_s: 1, picture: {method: capture, intent: 挥手}}\n'
            '  - {id: S2, scene: 站台, planned_duration_s: 1, picture: {method: generate, intent: 列车远去}}\n'))
        self.start('04', 'collaborative')
        paper = self.call('export', *self.run_args, '--kind', 'shooting')
        self.assertIn('挥手', (self.root / paper['path']).read_text(encoding='utf-8'))
        self.write(ep+'提示词/创作任务.yaml',
                   'tasks: [{id: T2, kind: video, shot_ids: [S2], target: {mode: generic}}]\n')
        sheet = self.call('export', *self.run_args, '--kind', 'creative', '--task', 'T2')
        self.call('creative adopt', *self.signed, '--task', 'T2', '--sha256', sheet['sha256'])
        self.finish(sheet['path'])
        self.start('05')
        for shot, source in [('S1','capture'), ('S2','generated')]:
            path = self.write(ep+'素材/'+shot+'.mp4', shot.encode())
            origin = [] if shot == 'S1' else ['--prompt-kind','video','--prompt-task','T2',
                                                '--prompt-sha256',sheet['sha256']]
            self.call('media register', *self.run_args, '--asset', shot, '--version', 'v1',
                      '--source', source, '--shot', shot, '--path', path, *origin)
        signed_index = (self.root / ep / '素材索引.yaml').read_bytes()
        self.finish(ep+'素材索引.yaml')
        self.start('06')
        for shot in ('S1','S2'):
            self.call('media select', *self.signed, '--asset', shot, '--version', 'v1',
                      '--role', 'picture', '--object', shot)
        preview = self.call('edit draft', *self.run_args)
        self.call('edit draft', *self.signed, '--apply', preview['preview_sha256'])
        handoff = self.call('edit handoff', *self.run_args)
        self.finish(handoff['path'])
        self.start('07')
        movie = self.write(ep+'交付/手剪/车站.mp4', b'mock-cut')
        review = self.call('delivery review', *self.signed, '--version', 'v1', '--path', movie,
                           '--reviewer', 'human', '--verdict', 'approve', '--silent',
                           '--picture-evidence', '模拟核对两镜顺序', '--sound-evidence', '按立项静音',
                           '--edit-note', '按确认版导出', '--handoff', handoff['path'])
        self.assertEqual(review['binding'], 'handoff')
        self.finish(review['path'])
        self.start('08')
        package = self.call('delivery prepare', *self.signed, '--review', review['id'],
                            '--channel', '模拟渠道', '--title', '车站', '--description', '静音短片')
        receipt = self.call('delivery receipt', *self.signed, '--package', package['id'], '--receipt', 'mock-post')
        self.finish(receipt['path'])
        self.start('09')
        retro = self.call('delivery retrospect', *self.signed, '--publication', receipt['id'],
                          '--source', '模拟反馈', '--observation', '挥手过短', '--next-step', '下一集延长半秒')
        self.finish(retro['path'])
        self.assertFalse(self.call('check', episode=False).get('pending'))
        pack = self.call('record pack', episode=False)
        restored = self.root.parent / '还原'
        result = self.call('record restore', '--archive', str(self.root / pack['path']), root=restored, episode=False)
        self.assertTrue(result['pending'])
        self.assertFalse((restored / movie).exists())
        self.assertEqual((restored / sheet['path']).read_bytes(), (self.root / sheet['path']).read_bytes())
        self.assertEqual(pack['companions'], result['companions'])
        paths = {item['path'] for item in pack['companions']}
        self.assertTrue({handoff['path'], review['path'], package['path'], movie, receipt['path'], retro['path']} <= paths)
        snapshot = next(p for p in paths if '/定稿原件/' in p)
        self.assertEqual((self.root / snapshot).read_bytes(), signed_index)
        self.assertNotEqual((restored / ep / '素材索引.yaml').read_bytes(), signed_index)
        for item in result['companions']:
            target = restored / item['path']
            self.assertFalse(target.exists())
            raw = (self.root / item['path']).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), item['sha256'])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        self.assertFalse(self.call('check', root=restored, episode=False).get('pending'))
        self.assertEqual(self.call('record pack', root=restored, episode=False)['sha256'], pack['sha256'])
