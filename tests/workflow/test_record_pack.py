"""从临时作品交接纯文字记录，核对作者原件、归档边界和还原失败行为。"""
import hashlib
import json
import os
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import warnings
import zipfile

import yaml

from muxia import project, record_pack, stages, storage, views


class RecordPackTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.base), USERPROFILE=str(self.base)))
        self.root = self.base / '站房 外景'
        self.info = project.init_project(self.root)
        project.add_episode(self.root, 'EP01')
        self.episode = self.root / '分集/EP01'
        self.target = self.base / '搬家的作品'

    def package(self):
        result = record_pack.pack_project(self.root)
        path = self.root / result['path']
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), result['sha256'])
        return path

    def rewrite(self, path, change, *, rehash=False):
        with zipfile.ZipFile(path) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        change(files)
        if rehash:
            index = json.loads(files['交接清单.json'])
            index['files'] = {name: hashlib.sha256(raw).hexdigest()
                              for name, raw in files.items() if name != '交接清单.json'}
            files['交接清单.json'] = json.dumps(index).encode()
        bad = self.base / '改过的.zip'
        with zipfile.ZipFile(bad, 'w') as archive:
            for name, raw in files.items():
                archive.writestr(name, raw)
        return bad

    def test_new_work_default_stays_out_of_the_archive_and_restore(self):
        from muxia import notice_policy
        notice_policy.settings(choice="new", expect=notice_policy.settings()["expect"])
        self.root = self.base / "另一部"
        project.init_project(self.root, kind="series")
        project.add_episode(self.root, "EP01")
        self.assertTrue((self.root / notice_policy.WORK).is_file())
        archive = self.package()
        with zipfile.ZipFile(archive) as bundle:
            self.assertFalse(any("private" in name.split("/") for name in bundle.namelist()))
        record_pack.restore_project(self.target, archive)
        self.assertFalse((self.target / notice_policy.WORK).exists())

    def test_move_preserves_original_and_portable_fields(self):
        hidden = '/Volumes/simulated-private-mount/source'
        manuscript = b'\xef\xbb\xbf' + '[[line:L1]]\r\n@旅客\r\n 等我一下。\r\n'.encode()
        script = self.episode / '剧本.fountain'
        script.write_bytes(manuscript)
        run = stages.open_stage(self.root, '02', 'EP01')
        stages.answer_stage(self.root, run['run_id'], 'human', '我写好，照原稿登记。', 'EP01')
        stages.finish_stage(self.root, run['run_id'], '分集/EP01/剧本.fountain', 'EP01', 'human')
        cut = self.episode / '影片.mov'
        cut.write_bytes(b'UNSELECTED-FILM')
        run = stages.open_stage(self.root, '06', 'EP01')
        stages.answer_stage(self.root, run['run_id'], 'human', '我来剪。', 'EP01')
        stages.finish_stage(self.root, run['run_id'], '分集/EP01/影片.mov', 'EP01', 'human')
        project.edit_record(self.root, None, lambda doc: doc.update(local_mount=hidden))
        (self.root / 'private').mkdir(exist_ok=True)
        (self.root / 'private' / '设备.md').write_text(hidden, encoding='utf-8')
        (self.root / '立项稿.yaml').write_text(f'premise: 清晨等车\n# {hidden}\n', encoding='utf-8')
        board = {'shots': [{'id': 'S1', 'scene': '站房', 'picture': {
            'method': 'capture', 'intent': '看向站台', 'media_mount': hidden},
            'line_ids': ['L1'], 'device_path': hidden}], 'local': hidden}
        (self.episode / '分镜.yaml').write_text(yaml.safe_dump(board, allow_unicode=True), encoding='utf-8')
        before = script.read_bytes()
        archive = self.package()
        self.assertEqual(self.package(), archive)
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(set(bundle.namelist()), {
                '项目.yaml', '立项稿.yaml', '分集/EP01/分镜.yaml', '分集/EP01/制作记录.yaml',
                '分集/EP01/剧本.fountain', '交接清单.json',
            })
            for name in bundle.namelist():
                self.assertNotIn(hidden.encode(), bundle.read(name))
            self.assertEqual(bundle.read('分集/EP01/剧本.fountain'), before)
        result = record_pack.restore_project(self.target, archive)
        self.assertEqual(result['project_id'], self.info['project_id'])
        self.assertEqual(result['episodes'], ['EP01'])
        self.assertEqual([check['status'] for check in result['artifact_checks']], ['matched', 'not_in_pack'])
        exported = record_pack.pack_project(self.root)
        self.assertEqual(exported['artifact_checks'], result['artifact_checks'])
        self.assertIn('媒体', exported['notice'])
        self.assertIn('分集/EP01/剧本.fountain', exported['included_files'])
        self.assertNotIn('分集/EP01/影片.mov', exported['included_files'])
        self.assertEqual((self.target / '分集/EP01/剧本.fountain').read_bytes(), before)
        self.assertEqual(script.read_bytes(), before)
        self.assertFalse((self.target / '分集/EP01/影片.mov').exists())
        self.assertEqual(project.open_record(self.root, 'EP01'), project.open_record(self.target, 'EP01'))
        self.assertEqual(project.check_project(self.target)['episodes'], ['EP01'])
        project.edit_record(self.root, None, lambda doc: doc.update(title='下一稿'))
        changed = self.package()
        self.assertNotEqual(changed, archive)
        self.assertTrue(archive.is_file())
        self.assertEqual(self.package(), changed)
        with self.assertRaisesRegex(ValueError, '已存在'):
            record_pack.restore_project(self.target, changed)
        self.assertEqual(project.open_record(self.target)['title'], self.info['title'])

    def test_grok_voice_without_model_needs_v4_and_preserves_source(self):
        (self.episode / '剧本.fountain').write_text('[[line:L017]]\n@兰\n等我一下。\n', encoding='utf-8')
        path = self.episode / '提示词/语音任务.yaml'
        path.parent.mkdir()
        task = {'id': 'A01', 'lines': [{'line': 'L017'}],
                'target': {'mode': 'platform', 'platform': 'Grok', 'entry': 'https://api.x.ai/v1/tts'},
                'provider': {'name': 'craft-audio-prompts', 'sha256': 'a' * 64,
                             'resources': ['SKILL.md', 'references/platform-grok.md']}}
        path.write_bytes(project._record_bytes({'tasks': [task]}))
        archive = self.package()
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(json.loads(bundle.read('交接清单.json'))['version'], 4)
        record_pack.restore_project(self.target, archive)
        restored = storage.read_yaml(self.target / path.relative_to(self.root))
        self.assertEqual(restored['tasks'], [task])

    def test_mixed_storyboard_cues_references_and_transitions_survive_move(self):
        board = {
            'episode': 'EP01',
            'shots': [
                {'id': 'SH03', 'scene': 'SC01', 'picture': {'method': 'capture', 'intent': '看向窗外'}},
                {'id': 'SH04', 'scene': 'SC01', 'planned_duration_s': 5, 'picture': {
                    'method': 'generate', 'intent': '清晨的空站台', 'references': [
                        {'role': 'first_frame', 'asset': 'station_dawn', 'version': 'v2'}]},
                 'transition_in': {'from': 'SH03', 'kind': 'eyeline_cut'}},
                {'id': 'SH05', 'scene': 'SC01', 'picture': {'method': 'capture', 'intent': '钥匙落桌'}},
            ],
            'sound_cues': [
                {'id': 'VO01', 'kind': 'narration', 'source': 'recorded', 'line': 'L017',
                 'start': {'shot': 'SH04', 'offset_s': 0}},
                {'id': 'BG01', 'kind': 'music', 'source': 'library',
                 'span': {'from_shot': 'SH03', 'through_shot': 'SH05'}},
                {'id': 'FX01', 'kind': 'effect', 'source': 'generate', 'intent': '钥匙轻碰木桌一次',
                 'start': {'shot': 'SH05', 'offset_s': 3}},
            ],
        }
        source = deepcopy(board)
        marker = '/Volumes/local-root/mock'
        for mapping in (source, source['shots'][1]['picture']['references'][0],
                        source['shots'][1]['transition_in'], source['sound_cues'][0],
                        source['sound_cues'][0]['start'], source['sound_cues'][1]['span']):
            mapping['local_binding'] = marker
        (self.episode / '分镜.yaml').write_text(yaml.safe_dump(source, allow_unicode=True), encoding='utf-8')
        (self.episode / '剧本.fountain').write_text('[[line:L017]]\n@旁白\n等一班车。\n', encoding='utf-8')
        archive = self.package()
        with zipfile.ZipFile(archive) as bundle:
            self.assertNotIn(marker.encode(), bundle.read('分集/EP01/分镜.yaml'))
        record_pack.restore_project(self.target, archive)
        self.assertEqual(storage.read_yaml(self.target / '分集/EP01/分镜.yaml'), board)

    def test_changed_signed_content_and_archive_conflict(self):
        script = self.episode / '剧本.fountain'
        script.write_bytes('原稿。'.encode())
        run = stages.open_stage(self.root, '02', 'EP01')['run_id']
        stages.answer_stage(self.root, run, 'human', '我来。', 'EP01')
        signed = stages.finish_stage(self.root, run, '分集/EP01/剧本.fountain', 'EP01', 'human')
        script.write_bytes('改稿。'.encode())
        archive = self.package()
        result = record_pack.restore_project(self.target, archive)
        self.assertEqual(result['artifact_checks'][0]['status'], 'changed')
        self.assertEqual(project.open_record(self.target, 'EP01')['stage_runs'][0]['artifact'], signed['artifact'])
        archive.write_bytes(b'user annotation')
        with self.assertRaisesRegex(ValueError, '同名记录包'):
            record_pack.pack_project(self.root)
        self.assertEqual(archive.read_bytes(), b'user annotation')

    def test_rejects_unlisted_damaged_duplicate_and_future_archives(self):
        good = self.package()
        def version(files):
            manifest = json.loads(files['交接清单.json'])
            manifest['version'] = 99
            files['交接清单.json'] = json.dumps(manifest).encode()

        def other_project(files):
            manifest = json.loads(files['交接清单.json'])
            manifest['project_id'] = '另一个项目'
            files['交接清单.json'] = json.dumps(manifest).encode()

        for change, rehash in [
                (lambda files: files.update({'../越界.md': b'no'}), True),
                (lambda files: files.update({'分集/EP01/媒体.mp4': b'no'}), True),
                (lambda files: files.update({'分集/EP01/分镜.yaml': b'{}'}), False),
                (lambda files: files.update({'项目.yaml': files['项目.yaml'] + b'local: private\n'}), True),
                (lambda files: files.update({'项目.yaml': files['项目.yaml'] + b'title: twice\n'}), True),
                (lambda files: files.update({'分集/EP01/剧本.fountain': b'\x00media'}), True),
                (lambda files: files.pop('分集/EP01/制作记录.yaml'), True), (version, False), (other_project, False)]:
            bad = self.rewrite(good, change, rehash=rehash)
            with self.subTest(change=change), self.assertRaises((OSError, ValueError)):
                record_pack.restore_project(self.target, bad)
            self.assertFalse(self.target.exists())
            self.assertFalse(list(self.base.glob('.muxia-create-*')))
        repeated = self.base / '重复.zip'
        repeated.write_bytes(good.read_bytes())
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            with zipfile.ZipFile(repeated, 'a') as archive:
                archive.writestr('项目.yaml', b'x')
        with self.assertRaisesRegex(ValueError, '重复'):
            record_pack.restore_project(self.target, repeated)
        repeated.write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError, '损坏'):
            record_pack.restore_project(self.target, repeated)
        self.assertFalse(self.target.exists())
        with patch.object(storage, 'atomic_write', side_effect=OSError('模拟写盘失败')):
            with self.assertRaises(OSError):
                record_pack.restore_project(self.target, good)
        self.assertFalse(self.target.exists())
        self.assertTrue(record_pack.restore_project(self.target, good)['valid'])

    def test_rejects_private_or_local_artifact_pointer(self):
        run = stages.open_stage(self.root, '06', 'EP01')['run_id']
        stages.answer_stage(self.root, run, 'human', '我来。', 'EP01')
        (self.episode / '核验.md').write_bytes(b'evidence')
        stages.finish_stage(self.root, run, '分集/EP01/核验.md', 'EP01', 'human')
        path = self.episode / '制作记录.yaml'
        baseline = project.open_record(self.root, 'EP01')
        for value in ('private/核验.md', '分集/EP01/私人资料/授权.md', '分集/EP01/LoCaL/授权.md',
                      '分集/EP01/PERSONAL/授权.md', r'分集\EP01\私密\授权.md', '/outside/file.mov',
                      r'D:\capture\source.mov', '../file.mov'):
            edited = deepcopy(baseline)
            edited['stage_runs'][0]['artifact']['path'] = value
            path.write_text(yaml.safe_dump(edited, allow_unicode=True), encoding='utf-8')
            with self.subTest(value=value), self.assertRaises(ValueError):
                record_pack.pack_project(self.root)
        self.assertFalse((self.root / '交接').exists())

    def test_private_asset_version_and_sound_bindings_stay_local(self):
        ref = {'role': 'first_frame', 'asset': 'personal-library/站台', 'version': 'v2'}
        cue = {'id': 'FX1', 'kind': 'effect', 'source': 'local-recording',
               'start': {'shot': 'SH1', 'offset_s': 0}}
        board = {'shots': [{'id': 'SH1', 'scene': 'SC1', 'picture': {
            'method': 'generate', 'intent': '列车进站', 'references': [ref]}}], 'sound_cues': [cue]}
        path = self.episode / '分镜.yaml'
        for field, key, private in [(ref, 'asset', r'素材\PeRsOnAl\站台'), (ref, 'version', '版本/私密/v2'),
                                    (cue, 'source', '声音/LOCAL./底噪'), (cue, 'source', '声音/私人资料/拟音')]:
            previous = field[key]
            field[key] = private
            path.write_text(yaml.safe_dump(board, allow_unicode=True), encoding='utf-8')
            with self.subTest(key=key, private=private), self.assertRaisesRegex(ValueError, '本机绑定'):
                record_pack.pack_project(self.root)
            field[key] = previous
        self.assertFalse((self.root / '交接').exists())
        path.write_text(yaml.safe_dump(board, allow_unicode=True), encoding='utf-8')
        self.assertTrue(self.package().is_file())

    def voice_fixture(self):
        cards = self.root / '系列设定/声音卡.yaml'
        cards.parent.mkdir()
        cards.write_text('voices: {V1: {description: 低声}}\n# local-only-comment\n', encoding='utf-8')
        tasks = self.episode / '提示词/语音任务.yaml'
        tasks.parent.mkdir()
        tasks.write_text('tasks: [{id: A01, target: {mode: manual}, cue_ids: [VO1], '
                         'lines: [{line: L1, voice: V1}, {line: L2, voice: V1}]}]\n', encoding='utf-8')
        (self.episode / '分镜.yaml').write_text(
            'shots: [{id: S1, scene: 站台, picture: {method: capture, intent: 等车}}]\n'
            'sound_cues: [{id: VO1, kind: narration, source: manual, owner: audio, line_ids: [L1, L2]}]\n',
            encoding='utf-8')
        (self.episode / '剧本.fountain').write_text('[[line:L1]]\n@旁白\n等我。\n\n[[line:L2]]\n@旁白\n等我。\n',
                                                  encoding='utf-8')
        run = stages.open_stage(self.root, '04', 'EP01')['run_id']
        stages.answer_stage(self.root, run, 'human', '我核对台本。', 'EP01')
        return cards, run

    def test_voice_handoff_keeps_adoption_history_and_review_selections(self):
        cards, run = self.voice_fixture()
        versions = []
        for number, voice in enumerate(('低声', '快一些', '轻声', '等待再修改')):
            cards.write_text(f'voices: {{V1: {{description: {voice}}}}}\n# local-only-comment\n', encoding='utf-8')
            draft = views.export_sheet(self.root, run, 'voice', 'EP01', task_id='A01')
            versions.append(draft)
            if number in (0, 2):
                stages.adopt_voice(self.root, 'EP01', run, 'A01', draft['sha256'], 'human')
            elif number == 1:
                review = stages.open_stage(self.root, '07', 'EP01')['run_id']
                stages.answer_stage(self.root, review, 'human', '我审此版声音稿。', 'EP01')
                stages.finish_stage(self.root, review, draft['path'], 'EP01', 'human')
        (self.episode / '工作单/语音/A01/现场私稿.md').write_bytes(b'PRIVATE-NOTE')
        archive = self.package()
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(json.loads(bundle.read('交接清单.json'))['version'], 2)
            self.assertIn('系列设定/声音卡.yaml', bundle.namelist())
            self.assertIn('分集/EP01/提示词/语音任务.yaml', bundle.namelist())
            self.assertNotIn(b'local-only-comment', bundle.read('系列设定/声音卡.yaml'))
            self.assertEqual({n for n in bundle.namelist() if '/工作单/' in n},
                             {v['path'] for v in versions[:3]})
        restored = record_pack.restore_project(self.target, archive)
        self.assertTrue(restored['valid'])
        self.assertEqual(restored['artifact_checks'][0]['status'], 'matched')
        for v in versions[:3]:
            self.assertEqual((self.target / v['path']).read_bytes(), (self.root / v['path']).read_bytes())
        self.assertEqual(project.open_record(self.target, 'EP01'), project.open_record(self.root, 'EP01'))
        board = storage.read_yaml(self.target / '分集/EP01/分镜.yaml')
        self.assertEqual(board['sound_cues'][0]['line_ids'], ['L1', 'L2'])
        self.assertEqual(board['sound_cues'][0]['owner'], 'audio')
        regenerated = views.export_sheet(self.target, run, 'voice', 'EP01', task_id='A01')
        self.assertEqual(regenerated['sha256'], versions[-1]['sha256'])

    def test_voice_handoff_rejects_missing_unclaimed_changed_and_mislabelled_sheets(self):
        _, run = self.voice_fixture()
        sheet = views.export_sheet(self.root, run, 'voice', 'EP01', task_id='A01')
        stages.adopt_voice(self.root, 'EP01', run, 'A01', sheet['sha256'], 'human')
        archive = self.package()
        name = sheet['path']
        selected = self.root / name
        raw = selected.read_bytes()
        extra = raw + b'Another draft\n'
        rogue = name.replace(sheet['sha256'], hashlib.sha256(extra).hexdigest())

        def wrong_source(files):
            doc = yaml.safe_load(files['分集/EP01/制作记录.yaml'])
            doc['voice_adoptions'][0]['source_sha256'] = '0' * 64
            files['分集/EP01/制作记录.yaml'] = yaml.safe_dump(doc, allow_unicode=True).encode()

        for modify in (lambda files: files.pop(name), lambda files: files.update({rogue: extra}),
                       lambda files: files.update({name: b'changed'}), wrong_source,
                       lambda files: files.pop('系列设定/声音卡.yaml')):
            bad = self.rewrite(archive, modify, rehash=True)
            with self.assertRaises(ValueError):
                record_pack.restore_project(self.target, bad)
            self.assertFalse(self.target.exists())
        selected.unlink()
        with self.assertRaisesRegex(ValueError, '缺少已登记'):
            record_pack.pack_project(self.root)
        selected.write_bytes(raw + b'edited')
        with self.assertRaisesRegex(ValueError, '登记版本不符'):
            record_pack.pack_project(self.root)

    def test_legacy_external_voice_receipt_can_be_restored_without_sheet(self):
        text = ('<!-- muxia-voice EP01 A01 ' + '0' * 64 + ' -->\n原台本。\n').encode()
        name = views.voice_sheet_path('EP01', 'A01', hashlib.sha256(text).hexdigest())
        path = self.root / name
        path.parent.mkdir(parents=True)
        path.write_bytes(text)
        review = stages.open_stage(self.root, '07', 'EP01')['run_id']
        stages.answer_stage(self.root, review, 'human', '我审台本。', 'EP01')
        stages.finish_stage(self.root, review, name, 'EP01', 'human')
        def old_format(files):
            files.pop(name)
            manifest = json.loads(files['交接清单.json'])
            manifest['version'] = 1
            files['交接清单.json'] = json.dumps(manifest).encode()
        legacy = self.rewrite(self.package(), old_format, rehash=True)
        result = record_pack.restore_project(self.target, legacy)
        self.assertEqual(result['artifact_checks'][0]['status'], 'not_in_pack')
        self.assertFalse((self.target / name).exists())

    def test_signed_yaml_handoff_preserves_bytes_or_identifies_filtered_copy(self):
        relative = '分集/EP01/分镜.yaml'
        path = self.root / relative
        raw = b'\xef\xbb\xbf' + ("shots: [{id: SH1, scene: '站台 #3', picture: "
                                 "{method: capture, intent: '等车'}}]\r\n").encode()
        for index, (original, status) in enumerate(((raw, 'matched'), (raw + b'# local-only-note\n', 'filtered_copy'))):
            path.write_bytes(original)
            run = stages.open_stage(self.root, '03', 'EP01', new_round=bool(index))['run_id']
            stages.answer_stage(self.root, run, 'human', '我定稿。', 'EP01')
            stages.finish_stage(self.root, run, relative, 'EP01', 'human')
            packed = record_pack.pack_project(self.root)
            dest = self.base / f'接手{index}'
            restored = record_pack.restore_project(dest, self.root / packed['path'])
            self.assertEqual(packed['artifact_checks'][-1]['status'], status)
            self.assertEqual(restored['artifact_checks'], packed['artifact_checks'])
            if status == 'matched':
                self.assertEqual((dest / relative).read_bytes(), original)
            else:
                self.assertNotIn(b'local-only-note', (dest / relative).read_bytes())
                again = record_pack.pack_project(dest)
                self.assertEqual(again['artifact_checks'], restored['artifact_checks'])
                third = self.base / '再次交接'
                self.assertEqual(record_pack.restore_project(third, dest / again['path'])['artifact_checks'],
                                 again['artifact_checks'])
                (dest / relative).write_bytes((dest / relative).read_bytes().replace('等车'.encode(), '离开'.encode()))
                self.assertEqual(record_pack.pack_project(dest)['artifact_checks'][-1]['status'], 'changed')
            self.assertEqual(path.read_bytes(), original)

    def test_v3_restores_selected_creative_sheets_plans_and_notes_without_media(self):
        from muxia import creative, field_notes
        # Minimal real PCM audio. A receiving workstation initially has only its index.
        import io
        import wave
        recording = io.BytesIO()
        with wave.open(recording, 'wb') as wav:
            wav.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            wav.writeframes(bytes(1600))
        raw_audio = recording.getvalue()
        audio = '分集/EP01/素材/环境.wav'
        media_path = self.root / audio
        media_path.parent.mkdir()
        media_path.write_bytes(raw_audio)
        series = self.root / '系列设定/系列设定.yaml'
        series.parent.mkdir()
        series.write_text('characters: {C1: {name: 站长}}\nworld: {}\nfacts: {}\n', encoding='utf-8')
        board = self.episode / '分镜.yaml'
        board.write_text('shots: [{id: SH1, scene: 候车室, camera: 平视, picture: '
                         '{method: capture, intent: 等车}}]\n', encoding='utf-8')
        media = {'assets': [dict(id='A1', version='v1', path=audio, source='recording', shot='SH1',
                                 sha256=hashlib.sha256(raw_audio).hexdigest(), size_bytes=len(raw_audio),
                                 streams=['audio'], duration_ms=100, streams_ms={'audio': 100})],
                 'selections': [dict(object='SH1', role='sound', asset='A1', version='v1')]}
        edit = {'timebase': 'ms', 'placements': [dict(id='P1', asset='A1', version='v1', stream='audio',
                source_in_ms=0, source_out_ms=100, timeline_ms=200, track='A1', selection='sound', object='SH1')]}
        for filename, data in [('素材索引.yaml', media), ('剪辑.yaml', edit)]:
            (self.episode / filename).write_bytes(json.dumps(data, ensure_ascii=False, indent=2).encode())
        tasks = self.episode / '提示词/创作任务.yaml'
        tasks.parent.mkdir()
        run = stages.open_stage(self.root, '04', 'EP01')['run_id']
        stages.answer_stage(self.root, run, 'human', '我来核对本集版本。', 'EP01')
        result = []
        for brief in ('黄昏候车室', '清晨候车室', '草稿'):
            tasks.write_text(f'tasks: [{{id: I01, kind: image, brief: {brief}, '
                             'exact_text: [东站], target: {mode: generic}}]\n', encoding='utf-8')
            draft = creative.export_sheet(self.root, 'EP01', run, 'I01')
            if brief != '草稿':
                creative.adopt(self.root, 'EP01', run, 'I01', draft['sha256'], 'human')
            result.append(draft)
        shooting = views.export_sheet(self.root, run, 'shooting', 'EP01')
        field_notes.add_note(self.root, 'EP01', shooting['path'], 'N1', 'shot', 'SH1', 'camera', '低机位', '压低拍')
        archive = self.package()
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(json.loads(bundle.read('交接清单.json'))['version'], 3)
            self.assertNotIn(audio, bundle.namelist())
            self.assertNotIn(shooting['path'], bundle.namelist())
            self.assertNotIn(result[-1]['path'], bundle.namelist())
        def downgrade(files):
            index = json.loads(files['交接清单.json'])
            index['version'] = 2
            files['交接清单.json'] = json.dumps(index).encode()
        for edit_archive in (downgrade, lambda files: files.pop(result[0]['path']),
                             lambda files: files.update({audio: raw_audio})):
            invalid = self.rewrite(archive, edit_archive, rehash=True)
            with self.assertRaises(ValueError):
                record_pack.restore_project(self.target, invalid)
            self.assertFalse(self.target.exists())
        moved = record_pack.restore_project(self.target, archive)
        self.assertTrue(moved['valid'])
        for name in ('系列设定/系列设定.yaml', '分集/EP01/提示词/创作任务.yaml', '分集/EP01/素材索引.yaml',
                     '分集/EP01/剪辑.yaml', '分集/EP01/现场批注.yaml', *(v['path'] for v in result[:2])):
            self.assertEqual((self.target / name).read_bytes(), (self.root / name).read_bytes())
        self.assertFalse((self.target / audio).exists())
        self.assertTrue(any(item.get('path') == audio for item in moved.get('pending', [])))
        other = stages.open_stage(self.target, '03', 'EP01')['run_id']
        stages.answer_stage(self.target, other, 'human', '我合入现场批注。', 'EP01')
        merged = field_notes.apply_note(self.target, 'EP01', 'N1', other, 'human')
        self.assertEqual(merged['status'], 'applied')
        notes_path = self.target / '分集/EP01/现场批注.yaml'
        interrupted = storage.read_yaml(notes_path)
        interrupted['notes'][0]['status'] = 'applying'
        notes_path.write_bytes(project._record_bytes(interrupted))
        with self.assertRaisesRegex(ValueError, '批注'):
            record_pack.pack_project(self.target)

    def test_delivery_transfers_public_ledger_only_and_rejects_private_receipt(self):
        from muxia import delivery
        runs = []
        for key in ('07', '08', '09'):
            run = stages.open_stage(self.root, key, 'EP01')['run_id']
            stages.answer_stage(self.root, run, 'human', '我核对并登记。', 'EP01')
            runs.append(run)
        candidate = '分集/EP01/交付/手剪/样本.mp4'
        movie = self.root / candidate
        movie.parent.mkdir(parents=True)
        movie.write_bytes(b'fictional-movie-fixture')
        technical = dict(container='mp4', duration_ms=400, video_codec='h264', width=64, height=48,
                         fps='25/1', decoded=True)
        with patch.object(delivery, '_technical', return_value=technical):
            review = delivery.review(self.root, 'EP01', runs[0], 'v1', candidate, 'human', 'human', 'approve',
                                     '核对画面', '本片约定无声', silent=True, edit_note='回收首版。')
        package = delivery.prepare(self.root, 'EP01', runs[1], review['id'], '虚构渠道', '片名', '短片', 'human')
        post = delivery.record_publication(self.root, 'EP01', runs[1], package['id'], 'sample-42', 'human')
        delivery.retrospect(self.root, 'EP01', runs[2], post['id'], '公开样例统计', '末段停留时间长', '下集保留', 'human')
        ledger = '分集/EP01/交付登记.yaml'
        archive = self.package()
        with zipfile.ZipFile(archive) as bundle:
            self.assertIn(ledger, bundle.namelist())
            self.assertFalse(any('/交付/' in name for name in bundle.namelist()))
        def private_link(files):
            data = yaml.safe_load(files[ledger])
            publication = next(item for item in data['events'] if item['type'] == 'publication')
            # 单独核对 URL 边界；重做事件摘要后仍须拒绝私密链接。
            publication['channel_receipt'] = 'https://sample.example/video?session=private-fixture'
            publication['id'] = delivery._id(data, publication)
            data['events'] = data['events'][:data['events'].index(publication) + 1]
            files[ledger] = project._record_bytes(data)
        for modify in (private_link, lambda files: files.update({candidate: movie.read_bytes()})):
            with self.assertRaises(ValueError):
                record_pack.restore_project(self.target, self.rewrite(archive, modify, rehash=True))
            self.assertFalse(self.target.exists())
        result = record_pack.restore_project(self.target, archive)
        self.assertEqual((self.target / ledger).read_bytes(), (self.root / ledger).read_bytes())
        self.assertTrue(any(row.get('path') == candidate for row in result['pending']))
        self.assertFalse((self.target / candidate).exists())

    def test_generation_handoff_restores_authorized_version_and_existing_request(self):
        from muxia import jobs
        _, author = self.voice_fixture()
        taskfile = self.episode / '提示词/语音任务.yaml'
        taskfile.write_bytes(taskfile.read_bytes().replace(b'mode: manual', b'mode: generic'))
        sheet = views.export_sheet(self.root, author, 'voice', 'EP01', task_id='A01')
        stages.adopt_voice(self.root, 'EP01', author, 'A01', sheet['sha256'], 'human')
        execution = stages.open_stage(self.root, '05', 'EP01')['run_id']
        stages.answer_stage(self.root, execution, 'human', '我负责这次试音。', 'EP01')
        job = jobs.prepare(self.root, 'EP01', execution, 'voice', 'A01', sheet['sha256'],
                           '试音台', '网页', 'generate', '一次、0元', '只允许这版在试音台网页生成一次，零元。',
                           limit='0', unit='CNY', ceiling='0', basis='试音台本次为零元测试')
        request = job['request_id']
        self.assertTrue(jobs.dispatch(self.root, 'EP01', execution, request)['send_now'])
        jobs.reconcile(self.root, 'EP01', execution, request, 'accepted', '虚构的订单列表记录', 'OUT-01')
        ledger = '分集/EP01/生成交接.yaml'
        archive = self.package()
        def wrong_project(files):
            data = yaml.safe_load(files[ledger])
            data['project_id'] = 'another-fictional-project'
            files[ledger] = project._record_bytes(data)
        with self.assertRaises(ValueError):
            record_pack.restore_project(self.target, self.rewrite(archive, wrong_project, rehash=True))
        self.assertFalse(self.target.exists())
        self.assertTrue(record_pack.restore_project(self.target, archive)['valid'])
        self.assertEqual((self.target / ledger).read_bytes(), (self.root / ledger).read_bytes())
        self.assertEqual(jobs.list_jobs(self.target, 'EP01')['jobs'], jobs.list_jobs(self.root, 'EP01')['jobs'])
        self.assertFalse(jobs.dispatch(self.target, 'EP01', execution, request)['send_now'])
        self.assertEqual((self.target / sheet['path']).read_bytes(), (self.root / sheet['path']).read_bytes())


if __name__ == '__main__':
    unittest.main()
