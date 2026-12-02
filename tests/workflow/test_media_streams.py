"""通过含不等长音视频流的真实容器，核对源区间和历史素材索引。"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from muxia import media, project, render, stages, storage


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), '分轨时长实测需要 FFmpeg')
class MediaStreamLimits(unittest.TestCase):
    def make_clip(self, path, *, second_audio=False):
        args = ['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=64x48:r=25:d=1.2',
                '-f', 'lavfi', '-i', 'sine=frequency=640:duration=0.30:sample_rate=48000']
        if second_audio:
            args += ['-f', 'lavfi', '-i', 'sine=frequency=1200:duration=1.1:sample_rate=48000']
        args += ['-map', '0:v', '-map', '1:a']
        if second_audio:
            args += ['-map', '2:a']
        subprocess.run([*args, '-c:v', 'libx264', '-c:a', 'pcm_s16le' if path.suffix == '.mkv' else 'aac',
                        str(path)], check=True)

    def test_short_audio_rejected_in_new_old_and_inaccurate_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / '短片'
            project.init_project(root)
            project.add_episode(root, 'EP01')
            ep = root / '分集/EP01'
            (ep / '素材').mkdir()
            movie = ep / '素材/混合.mp4'
            self.make_clip(movie)
            record, edit = [stages.open_stage(root, key, 'EP01')['run_id'] for key in ('05', '06')]
            for run in (record, edit):
                stages.answer_stage(root, run, 'human', '由我核对。', 'EP01')
            row = media.register(root, 'EP01', record, 'C1', 'v1', movie.relative_to(root).as_posix(), 'capture')
            self.assertEqual(row['streams_ms'], {'video': 1200, 'audio': 300})
            handoff = root / media.handoff(root, 'EP01', edit)['path']
            envelope = storage.read_yaml(handoff)
            envelope['edit']['placements'] = [dict(id='A1', asset='C1', version='v1', stream='audio',
                                                  track='A', source_in_ms=700, source_out_ms=1100, timeline_ms=100)]
            returned = Path(tmp) / '回流.yaml'
            returned.write_bytes(project._record_bytes(envelope))
            with self.assertRaisesRegex(ValueError, 'audio'):
                media.receive(root, 'EP01', edit, returned, 'human')
            ledger_path = ep / '素材索引.yaml'
            ledger = storage.read_yaml(ledger_path)
            del ledger['assets'][0]['streams_ms']
            ledger_path.write_bytes(project._record_bytes(ledger))
            envelope['assets'] = ledger['assets']
            returned.write_bytes(project._record_bytes(envelope))
            with self.assertRaisesRegex(ValueError, 'audio'):
                media.receive(root, 'EP01', edit, returned, 'human')
            (ep / '剪辑.yaml').write_bytes(project._record_bytes(envelope['edit']))
            for old_or_inaccurate in (None, {'video': 1200, 'audio': 1200}):
                if old_or_inaccurate:
                    ledger['assets'][0]['streams_ms'] = old_or_inaccurate
                    ledger_path.write_bytes(project._record_bytes(ledger))
                with self.assertRaisesRegex(ValueError, 'audio'):
                    render.roughcut(root, 'EP01', edit, 64, 48, 25)
            self.assertFalse((ep / '交付/粗剪').exists())

    def test_duration_fallback_measures_first_selected_audio_stream(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '多声轨.mkv'
            self.make_clip(source, second_audio=True)
            duration = media._probe(source)
            self.assertAlmostEqual(duration['streams_ms']['video'], 1200, delta=1)
            self.assertAlmostEqual(duration['streams_ms']['audio'], 300, delta=1)
