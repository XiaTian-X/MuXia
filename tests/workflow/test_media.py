import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

import yaml

from muxia import media, project, stages, storage
from muxia.render import roughcut


class MediaWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "短片"
        project.init_project(self.root)
        project.add_episode(self.root, "EP01")
        self.ep = self.root / "分集/EP01"
        (self.ep / "分镜.yaml").write_text(
            "shots: [{id: SH01, scene: SC1, picture: {method: capture, intent: 钥匙落下}}]\n"
            "sound_cues: [{id: FX1, kind: effect, source: recorded}]\n", encoding="utf-8")
        self.five = stages.open_stage(self.root, "05", "EP01")["run_id"]
        self.six = stages.open_stage(self.root, "06", "EP01")["run_id"]
        for run in [self.five, self.six]:
            stages.answer_stage(self.root, run, "human", "由我选定这些镜头和声音", "EP01")
        self.directory = self.ep / "素材"
        self.directory.mkdir()
        self.audio = self.directory / "敲击.wav"
        with wave.open(str(self.audio), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            f.writeframes(struct.pack('<h', 7000) * 16000)

    def register(self, asset, version, path):
        return media.register(self.root, "EP01", self.five, asset, version, path.relative_to(self.root).as_posix(),
                              "recording", cue="FX1")

    def work(self):
        receipt = media.handoff(self.root, "EP01", self.six)
        return storage.read_yaml(self.root / receipt['path'])

    def receive(self, sheet):
        path = self.root.parent / "手剪回传.yaml"
        path.write_text(yaml.safe_dump(sheet, allow_unicode=True), encoding='utf-8')
        return media.receive(self.root, "EP01", self.six, path, "human")

    @unittest.skipUnless(shutil.which('ffprobe'), '实测媒体需要 ffprobe')
    def test_separate_intervals_conflict_and_missing_media(self):
        a = self.register('A1', 'v1', self.audio)
        same = self.register('A1', 'v1', self.audio)
        self.assertEqual(a, same)
        b_path = self.directory / "另一个镜次.wav"
        shutil.copyfile(self.audio, b_path)
        self.register('B1', 'v1', b_path)
        media.select(self.root, "EP01", self.six, "sound", "FX1", "A1", "v1", "human")
        edit = self.work()
        row = {'id':'P1','asset':'A1','version':'v1','source_in_ms':100,'source_out_ms':300,
               'timeline_ms':0,'track':'FX','stream':'audio','object':'FX1','selection':'sound'}
        edit['edit']['placements'] = [row, {**row, 'id':'P2','source_in_ms':540,'source_out_ms':890,'timeline_ms':700}]
        adopted = self.receive(edit)
        self.assertEqual(adopted, self.receive(edit))
        old = (self.ep / "剪辑.yaml").read_bytes()
        media.select(self.root, "EP01", self.six, "sound", "FX1", "B1", "v1", "human")
        with self.assertRaisesRegex(ValueError, "选条"):
            self.receive(edit)
        # 手剪软件不保留自定义列时，仍须识别这是旧选条上的同一段。
        for placement in edit['edit']['placements']:
            placement.pop('selection')
            placement.pop('object')
        with self.assertRaisesRegex(ValueError, "选条"):
            self.receive(edit)
        self.assertEqual((self.ep / "剪辑.yaml").read_bytes(), old)
        # 本集已答复 05，尚未交画面的 SH01 也应出现在缺件清单。
        self.assertEqual({p['task'] for p in media.check(self.root, 'EP01')}, {'P1','P2','SH01'})
        self.audio.rename(self.directory / "暂存在设备.wav")
        self.assertIn('A1', {p['task'] for p in media.check(self.root, 'EP01')})

    @unittest.skipUnless(shutil.which('ffprobe') and shutil.which('ffmpeg'), '真实粗剪需要 FFmpeg')
    def test_cli_multitrack_render_and_resume(self):
        self.register('A1','v1',self.audio)
        clip = self.directory / "蓝布.mp4"
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=blue:size=64x48:rate=25',
                        '-t','0.8','-c:v','libx264','-pix_fmt','yuv420p',str(clip)],check=True)
        media.register(self.root,'EP01',self.five,'V1','v1',clip.relative_to(self.root).as_posix(),'capture',shot='SH01')
        edit = self.work()
        edit['edit']['placements'] = [
            dict(id='P1',asset='V1',version='v1',stream='video',track='V1',timeline_ms=240,source_in_ms=80,source_out_ms=480),
            dict(id='P2',asset='A1',version='v1',stream='audio',track='A1',timeline_ms=360,source_in_ms=100,source_out_ms=500)]
        self.receive(edit)
        cli = Path(__file__).resolve().parents[2] / 'scripts/muxia_cli.py'
        args = [sys.executable,str(cli),'edit','render',str(self.root),'--episode','EP01','--run',self.six,
                '--width','64','--height','48','--fps','25','--json']
        receipt = json.loads(subprocess.check_output(args,cwd=self.root.parent))['data']
        output = self.root / receipt['path']
        self.assertEqual(receipt, roughcut(self.root,'EP01',self.six,64,48,25))
        self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(),receipt['sha256'])
        def pixels(at):
            return subprocess.check_output(['ffmpeg','-v','error','-ss',str(at),'-i',str(output),
                '-frames:v','1','-vf','scale=1:1','-f','rawvideo','-pix_fmt','rgb24','-'])
        self.assertLess(max(pixels(0.08)),20)
        self.assertGreater(pixels(0.40)[2],150)
        self.assertLess(max(pixels(0.68)),20)
        samples = subprocess.check_output(['ffmpeg','-v','error','-i',str(output),'-vn','-ac','1',
                                         '-ar','16000','-f','s16le','-'])
        values = [i[0] for i in struct.iter_unpack('<h',samples)]
        self.assertLess(max(map(abs,values[1000:2500])),200)
        self.assertGreater(max(map(abs,values[6500:9000])),500)
        output.write_bytes(b'editor annotation')
        with self.assertRaisesRegex(ValueError,'粗剪文件'):
            roughcut(self.root,'EP01',self.six,64,48,25)
