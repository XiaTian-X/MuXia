import hashlib
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch
import wave

from muxia import project, speech, stages, views


class SpeechBridge(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffprobe'), '回收媒体需要 ffprobe')
    def test_only_selected_text_runs_and_retry_recovers_missing_registration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / '试读'
            project.init_project(root)
            project.add_episode(root, 'EP01')
            ep = root / '分集/EP01'
            (ep / '提示词').mkdir()
            script = ep / '剧本.fountain'
            script.write_text('[[line:L1]]\n@旁白\n（顿一下）\n钥匙放回桌面。\n', encoding='utf-8')
            (ep / '提示词/语音任务.yaml').write_text(
                'tasks: [{id: A1, target: {mode: generic}, lines: [{line: L1}]}]', encoding='utf-8')
            run = stages.open_stage(root, '04', 'EP01')['run_id']
            stages.answer_stage(root, run, 'human', '我先选稿', 'EP01')
            sheet = views.export_sheet(root, run, 'voice', 'EP01', task_id='A1')
            stages.adopt_voice(root, 'EP01', run, 'A1', sheet['sha256'], 'human')
            run = stages.open_stage(root, '05', 'EP01')['run_id']
            args = (root, 'EP01', run, 'A1', 'L1', sheet['sha256'], '本地测试声线')
            def spoken(text, voice, directory):
                self.assertEqual((text, voice), ('钥匙放回桌面。', '本地测试声线'))
                with wave.open(str(directory / '试读.aiff'), 'wb') as wav:
                    wav.setparams((1, 2, 16000, 0, 'NONE', 'NONE'))
                    wav.writeframes(struct.pack('<h', 1700) * 5000)
            with patch.object(speech, '_speak', side_effect=spoken) as engine:
                with self.assertRaises(ValueError):
                    speech.synthesize(*args)
                self.assertEqual(engine.call_count, 0)
                stages.answer_stage(root, run, 'ai', '用指定声音本机试读这一句。', 'EP01')
                with patch.object(speech.media, '_register', side_effect=OSError('登记暂时失败')):
                    with self.assertRaises(OSError):
                        speech.synthesize(*args)
                receipt = speech.synthesize(*args)
                self.assertEqual(receipt, speech.synthesize(*args))
                self.assertEqual(engine.call_count, 1)
                self.assertEqual(receipt['origin']['sha256'], sheet['sha256'])
                self.assertEqual(receipt['sha256'], hashlib.sha256((root / receipt['path']).read_bytes()).hexdigest())
                script.write_text(script.read_text(encoding='utf-8').replace('桌面','门前'), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, '依据'):
                    speech.synthesize(*args)
