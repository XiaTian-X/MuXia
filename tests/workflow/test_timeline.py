"""虚构字节与模拟探测。仅在临时作品里验证缺件、预览和确认。"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from muxia import asset_review, cli, media, project, record_pack, stages, storage, subtitles, timeline, work_items


class Timeline(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root, self.ep = Path(temp.name) / '站台', 'EP01'
        project.init_project(self.root)
        project.add_episode(self.root, self.ep)
        self.folder = self.root / '分集/EP01'
        (self.folder / '素材').mkdir()
        self.path = self.folder / '剪辑.yaml'
        self.board = self.folder / '分镜.yaml'
        self.board.write_text(
            'shots:\n'
            '  - {id: S1, scene: 站, shoot_order: 2, planned_duration_s: 1, picture: {method: capture, intent: 出门}}\n'
            '  - {id: S2, scene: 站, shoot_order: 1, planned_duration_s: 1, picture: {method: generate, intent: 到站}}\n'
            'sound_cues:\n'
            '  - {id: F, kind: effect, source: recorded, start: {shot: S2, offset_s: 0.2}}\n'
            '  - {id: M, kind: music, source: existing, span: {from_shot: S1, through_shot: S2}}\n',
            encoding='utf-8')
        self.five = stages.open_stage(self.root, '05', self.ep)['run_id']
        self.six = stages.open_stage(self.root, '06', self.ep)['run_id']
        stages.answer_stage(self.root, self.six, 'human', '我核对剪辑', self.ep)
        probe = patch.object(media, '_probe', side_effect=AssertionError('不得探测实际媒体'))
        probe.start()
        self.addCleanup(probe.stop)

    def start(self):
        stages.answer_stage(self.root, self.five, 'human', '我负责收集素材', self.ep)

    def add(self, name, stream, *, shot=None, cue=None, length=4000):
        path = self.folder / '素材' / (name + '.fixture')
        path.write_bytes(name.encode())
        report = {'streams': [stream], 'duration_ms': length, 'streams_ms': {stream: length}}
        with patch.object(media, '_probe', return_value=report):
            return media.register(self.root, self.ep, self.five, name, 'v1', path.relative_to(self.root).as_posix(),
                                  'capture', shot=shot, cue=cue)

    def select(self, role, obj, name, **kw):
        media.select(self.root, self.ep, self.six, role, obj, name, 'v1', 'human', **kw)

    def populate(self, music_length=4000):
        self.start()
        self.add('B', 'video', shot='S2')
        self.add('A', 'video', shot='S1')
        mic = self.add('R', 'audio', shot='S2')
        self.add('FX', 'audio', cue='F')
        self.add('Music', 'audio', cue='M', length=music_length)
        self.select('picture', 'S1', 'A')
        self.select('sound', 'F', 'FX', start=100, end=250)
        self.select('sound', 'M', 'Music')
        pick = dict(role='picture', object='S2', asset='B', version='v1', source_in_ms=300, source_out_ms=1300,
                    take_id='T1', take='二次', sync=dict(asset='R', version='v1', sha256=mic['sha256'], offset_ms=100))
        with project.project_lock(self.root):
            ledger = media._ledger(self.root, self.ep)
            media.apply_selection(self.root, self.ep, ledger, pick, self.six, 'human')
            media._save(self.root, self.ep, '素材索引.yaml', ledger)

    def plan(self, duration=None, preview=None, actor='human'):
        args = dict(placement='V1', duration_ms=duration) if duration is not None else {}
        if preview:
            args.update(apply=preview['preview_sha256'], decided_by=actor)
        return timeline.plan(self.root, self.ep, self.six, **args)

    def test_expectations_start_after_answer_and_track_exact_disconnected_version(self):
        self.assertEqual(media.check(self.root, self.ep), [])
        self.start()
        missing = {p['task']: p for p in media.check(self.root, self.ep)}
        self.assertEqual(set(missing), {'S1', 'S2', 'F', 'M'})
        self.assertEqual((missing['S2']['method'], missing['S2']['state']), ('generate', 'missing'))
        a = self.add('A', 'video', shot='S1')
        self.add('B', 'video', shot='S1')
        received = next(p for p in media.check(self.root, self.ep) if p['task'] == 'S1')
        self.assertEqual((received['state'], len(received['candidates'])), ('unselected', 2))
        self.select('picture', 'S1', 'A')
        file = self.root / a['path']
        original = file.read_bytes()
        file.unlink()
        def problem():
            return next(p for p in media.check(self.root, self.ep) if p['task'] == 'S1')
        self.assertEqual(problem()['state'], 'offline')
        file.write_bytes(original)
        self.assertNotIn('S1', [p['task'] for p in media.check(self.root, self.ep)])
        asset_review.review(self.root, self.ep, self.five, 'Q1', 'A', 'v1', 'video', a['sha256'],
                            'human', 'human', 'retake', '过曝', follow_up='黄昏补拍')
        self.assertIn('黄昏补拍', problem()['reason'])

    def test_partial_and_short_music_preserve_todos_and_never_overwrite(self):
        self.start()
        self.add('B', 'video', shot='S2')
        self.select('picture', 'S2', 'B')
        preview = self.plan()
        self.assertFalse(preview['can_apply'])
        self.assertEqual(preview['edit']['placements'][0]['timeline_ms'], 1000)
        self.assertIn('S1', [p['task'] for p in preview['pending']])
        with self.assertRaisesRegex(ValueError, '待办'):
            self.plan(preview=preview)
        self.assertFalse(self.path.exists())
        self.populate(music_length=1900)
        self.assertIn('时长不足', str(self.plan()['pending']))
        self.assertFalse(self.path.exists())

    def test_cli_authority_retry_and_existing_editor_cut(self):
        self.populate()
        def call(*extra):
            parser = cli._parser()
            return cli._dispatch(parser.parse_args(['edit', 'draft', str(self.root), '--episode', self.ep,
                                                    '--run', self.six, '--json', *extra]))
        preview = call()
        self.assertTrue(preview['can_apply'], preview['pending'])
        self.assertFalse(self.path.exists())
        with self.assertRaisesRegex(ValueError, '定稿人'):
            self.plan(preview=preview, actor='ai')
        with self.assertRaises(ValueError):
            call('--apply', preview['preview_sha256'])
        args = ('--apply', preview['preview_sha256'], '--decided-by', 'human')
        result = call(*args)
        self.assertEqual(result, call(*args))
        original = self.path.read_bytes()
        self.assertEqual(result['sha256'], hashlib.sha256(original).hexdigest())
        self.assertFalse(call()['can_apply'])
        with self.assertRaisesRegex(ValueError, '覆盖'):
            self.plan(preview=call())
        self.assertEqual(self.path.read_bytes(), original)

    def test_grow_shrink_follow_sync_offset_span_and_caption_keep_raw_backup(self):
        self.populate()
        self.plan(preview=self.plan())
        (self.folder / '剧本.fountain').write_text('[[line:L1]]\n@兰\n到站了。\n', encoding='utf-8')
        subtitles.set_cue(self.root, self.ep, self.six, 'C', 'L1', 1200, 1650, 'human', placement='V2')
        raw = b'# original\n' + self.path.read_bytes()
        self.path.write_bytes(raw)
        preview = self.plan(1500)
        self.assertTrue(preview['can_apply'], preview['pending'])
        self.assertEqual(self.path.read_bytes(), raw)
        clips = {p['asset']: p for p in preview['edit']['placements']}
        self.assertEqual(list(clips), ['A', 'B', 'R', 'FX', 'Music'])
        self.assertEqual((clips['B']['timeline_ms'], clips['R']['timeline_ms']), (1500, 1500))
        self.assertEqual((clips['R']['source_in_ms'], clips['R']['source_out_ms']), (400, 1400))
        self.assertEqual(clips['FX']['timeline_ms'], 1700)
        self.assertEqual(clips['Music']['source_out_ms'], 2500)
        self.assertEqual(preview['edit']['subtitles'][0]['start_ms'], 1700)
        first = self.plan(1500, preview)
        self.assertEqual(first, self.plan(1500, preview))
        self.assertEqual((self.folder / '剪辑原稿' / (hashlib.sha256(raw).hexdigest()+'.yaml')).read_bytes(), raw)
        shrink = self.plan(700)
        self.assertTrue(shrink['can_apply'], shrink['pending'])
        self.plan(700, shrink)
        edit = storage.read_yaml(self.path)
        self.assertEqual(edit['subtitles'][0]['start_ms'], 900)
        self.assertEqual(media.check(self.root, self.ep), [])

    def test_stale_basis_returned_source_range_fixed_overlap_and_cycle(self):
        self.populate()
        preview = self.plan()
        stages.review_artifact(self.root, self.ep, self.five, '分集/EP01/分镜.yaml', 'S1', 'human', 'revise', '改构图')
        self.assertFalse(self.plan()['can_apply'])
        with self.assertRaises(ValueError):
            self.plan(preview=preview)
        stages.review_artifact(self.root, self.ep, self.five, '分集/EP01/分镜.yaml', 'S1', 'human', 'approve', '已复核')
        self.plan(preview=self.plan())
        too_long = self.plan(6000)
        self.assertFalse(too_long['can_apply'])
        pending = self.plan(1200)
        original = self.path.read_bytes() + b'# retained\n'
        self.path.write_bytes(original)
        with self.assertRaisesRegex(ValueError, '基础'):
            self.plan(1200, pending)
        self.assertEqual(self.path.read_bytes(), original)
        edit = storage.read_yaml(self.path)
        edit['placements'][1]['timing'] = {'fixed': True}
        self.path.write_bytes(project._record_bytes(edit))
        conflict = self.plan(1300)
        self.assertIn('固定', str(conflict['warnings']))
        self.assertIn('重叠', str(conflict['pending']))
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.plan(1300, conflict)
        self.assertEqual(before, self.path.read_bytes())
        edit['placements'][1]['timing'] = {'after': 'V2'}
        self.path.write_bytes(project._record_bytes(edit))
        self.assertIn('循环', str(self.plan(900)['pending']))

    def test_fixed_caption_conflicts_and_changed_dialogue_never_rebind_silently(self):
        self.populate()
        self.plan(preview=self.plan())
        script = self.folder / '剧本.fountain'
        script.write_text('[[line:L1]]\n@兰\n等车。\n', encoding='utf-8')
        subtitles.set_cue(self.root, self.ep, self.six, 'C', 'L1', 1000, 1250, 'human', placement='V2')
        subtitles.set_cue(self.root, self.ep, self.six, 'D', 'L1', 1500, 1800, 'human')
        old = self.path.read_bytes()
        conflict = self.plan(1400)
        self.assertFalse(conflict['can_apply'])
        self.assertIn('字幕重叠', str(conflict['pending']))
        self.assertIn('固定时码', str(conflict['warnings']))
        valid = self.plan(1100)
        self.assertEqual(valid['edit']['subtitles'][1]['start_ms'], 1500)
        script.write_text('[[line:L1]]\n@兰\n上车。\n', encoding='utf-8')
        self.assertIn('改稿', str(self.plan(1100)['pending']))
        with self.assertRaises(ValueError):
            self.plan(1100, valid)
        self.assertEqual(self.path.read_bytes(), old)

    def test_item_owner_and_native_audio_need_actual_sound_selection(self):
        stages.answer_stage(self.root, self.five, 'collaborative', '分工核对', self.ep,
                            '人审', '协助', 'human', '按单交回')
        work_items.update(self.root, self.ep, self.five, 'decide', 'S1', 'ai', kind='shot',
                          decided_by='ai', reply='该镜由 AI 负责和定稿')
        board = storage.read_yaml(self.board)
        board['shots'] = board['shots'][:1]
        board['sound_cues'] = [dict(id='N', kind='同期', owner='video', source='同期',
                                    start={'shot': 'S1', 'offset_s': 0})]
        self.board.write_bytes(project._record_bytes(board))
        first = media.check(self.root, self.ep)[0]
        self.assertEqual((first['owner'], first['final_decider'], first['decision_ref']), ('ai', 'ai', 1))
        self.add('A', 'video', shot='S1')
        self.select('picture', 'S1', 'A')
        self.assertEqual(media.check(self.root, self.ep)[0]['state'], 'stream')
        path = self.folder / '素材' / 'av.fixture'
        path.write_bytes(b'synthetic AV')
        info = dict(streams=['video', 'audio'], streams_ms=dict(video=3000, audio=2000), duration_ms=3000)
        with patch.object(media, '_probe', return_value=info):
            media.register(self.root, self.ep, self.five, 'AV', 'v1', path.relative_to(self.root).as_posix(),
                           'capture', shot='S1')
        self.select('picture', 'S1', 'AV', start=100, end=1100)
        self.assertEqual(media.check(self.root, self.ep)[0]['state'], 'unselected')
        self.assertFalse(self.plan()['can_apply'])
        self.select('sound', 'S1', 'AV')
        proposal = self.plan()
        self.assertTrue(proposal['can_apply'], proposal['pending'])
        self.assertEqual(media.check(self.root, self.ep), [])
        audio = proposal['edit']['placements'][1]
        self.assertEqual((audio['stream'], audio['source_in_ms'], audio['source_out_ms']), ('audio', 100, 1100))

    def test_editor_roundtrip_retry_after_interrupted_write_and_v5_move(self):
        self.populate()
        self.plan(preview=self.plan())
        original = self.path.read_bytes()
        sheet = media.handoff(self.root, self.ep, self.six)
        envelope = storage.read_yaml(self.root / sheet['path'])
        envelope['edit'].pop('timing_receipt')
        for row in envelope['edit']['placements']:
            row.pop('timing')
        returned = self.root.parent / 'editor.yaml'
        returned.write_bytes(project._record_bytes(envelope))
        media.receive(self.root, self.ep, self.six, returned, 'human')
        self.assertEqual(self.path.read_bytes(), original)
        preview = self.plan(1400)
        write = storage.atomic_write
        def interrupted(path, raw):
            if path.resolve() == self.path.resolve():
                raise OSError('模拟断电')
            return write(path, raw)
        with patch.object(storage, 'atomic_write', side_effect=interrupted):
            with self.assertRaises(OSError):
                self.plan(1400, preview)
        self.assertEqual(self.path.read_bytes(), original)
        self.plan(1400, preview)
        package = self.root / record_pack.pack_project(self.root)['path']
        with zipfile.ZipFile(package) as archive:
            self.assertEqual(json.loads(archive.read('交接清单.json'))['version'], 5)
            self.assertFalse(any('剪辑原稿' in name or name.endswith('.fixture') for name in archive.namelist()))
        moved = self.root.parent / '转交'
        record_pack.restore_project(moved, package)
        self.assertEqual(media._edit(moved, self.ep), media._edit(self.root, self.ep))
        missing = media.check(moved, self.ep)
        self.assertEqual({p['task'] for p in missing if p.get('state') == 'offline'}, {'S1','S2','F','M'})

    def test_editor_can_keep_external_sync_while_dropping_picture_selection_columns(self):
        self.populate()
        self.plan(preview=self.plan())
        original = self.path.read_bytes()
        sheet = media.handoff(self.root,self.ep,self.six)
        envelope = storage.read_yaml(self.root/sheet['path'])
        for row in envelope['edit']['placements']:
            if row.get('selection') == 'picture':
                row.pop('selection')
                if row['object'] == 'S2':
                    row.pop('object')
        returned = self.root.parent/'partial-editor.yaml'
        returned.write_bytes(project._record_bytes(envelope))
        media.receive(self.root,self.ep,self.six,returned,'human')
        self.assertEqual(self.path.read_bytes(),original)
        envelope['edit']['placements'][0]['object'] = 'S2'
        returned.write_bytes(project._record_bytes(envelope))
        with self.assertRaisesRegex(ValueError,'部分选条'):
            media.receive(self.root,self.ep,self.six,returned,'human')
        self.assertEqual(self.path.read_bytes(),original)

    def test_explicit_native_cue_follows_cropped_picture_and_offset(self):
        self.start()
        board = storage.read_yaml(self.board)
        board['shots'] = board['shots'][:1]
        board['sound_cues'] = [dict(id='N',kind='同期',owner='video',source='同期',
                                   start={'shot':'S1','offset_s':0.25})]
        self.board.write_bytes(project._record_bytes(board))
        path = self.folder/'素材/av.fixture'
        path.write_bytes(b'AV')
        info = dict(streams=['video','audio'],streams_ms=dict(video=3000,audio=3000),duration_ms=3000)
        with patch.object(media,'_probe',return_value=info):
            media.register(self.root,self.ep,self.five,'AV','v1',path.relative_to(self.root).as_posix(),
                           'capture',shot='S1')
        self.select('picture','S1','AV',start=900,end=1900)
        self.select('sound','N','AV')
        proposal = self.plan()
        self.assertTrue(proposal['can_apply'],proposal['pending'])
        audio = proposal['edit']['placements'][1]
        self.assertEqual((audio['timeline_ms'],audio['source_in_ms'],audio['source_out_ms']),(250,1150,1900))
        self.assertEqual(audio['timing']['through'],'V1')
        board['sound_cues'].append(dict(id='N2',kind='同期',owner='video',source='同期',
                                        start={'shot':'S1','offset_s':0.5}))
        self.board.write_bytes(project._record_bytes(board))
        self.select('sound','N2','AV')
        self.assertIn('重复',str(self.plan()['pending']))
        self.select('sound','N','AV',start=1150,end=1400)
        self.assertTrue(self.plan()['can_apply'])
        self.select('sound','N','AV',start=0,end=400)
        self.assertFalse(self.plan()['can_apply'])

    def test_external_sync_and_identical_shot_sound_share_one_placement(self):
        self.populate()
        self.select('sound','S2','R',start=400,end=1400)
        proposal = self.plan()
        self.assertTrue(proposal['can_apply'],proposal['pending'])
        rows = [row for row in proposal['edit']['placements'] if row['asset']=='R']
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['object'],rows[0]['sync_to']),('S2','V2'))
