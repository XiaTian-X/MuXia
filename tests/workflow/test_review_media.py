"""在临时目录生成独立审阅用图、声、画，核对实测时间与像素。"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from muxia.review_media import frame_at, probe


class ToolAvailability(unittest.TestCase):
    def test_no_tool_is_not_a_successful_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            picture = Path(tmp) / '画.png'
            picture.write_bytes(b'not really an image')
            for missing in ('ffprobe', 'ffmpeg'):
                with patch('shutil.which', side_effect=lambda name: None if name == missing else name), \
                        self.assertRaisesRegex(ValueError, missing):
                    probe(picture, 'image')


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), '实测审阅媒体需要 FFmpeg')
class ReviewMedia(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def generate(self, name, source, *opts):
        path = self.root / name
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', source,
                        *opts, str(path)], check=True)
        return path

    def test_frame_at_same_instant_and_audio_tail(self):
        for fps, frame in ((25, 31), (30, 37)):
            path = self.generate(f'竖版{fps}.mp4', f'color=blue:s=48x64:r={fps}:d=2',
                                 '-f', 'lavfi', '-i', 'sine=duration=3:sample_rate=48000',
                                 '-c:v', 'libx264', '-c:a', 'aac')
            info = probe(path, 'video')
            self.assertEqual((info['width'], info['height']), (48, 64))
            self.assertEqual((info['frames'], info['fps_text']), (fps * 2, f'{fps}/1'))
            self.assertTrue(info['cfr'])
            self.assertFalse(info['alpha_channel'])
            self.assertTrue(info['has_audio'])
            self.assertEqual(info['duration_ms'], 3000)
            self.assertEqual(info['video_duration_ms'], 2000)
            self.assertIsNone(frame_at(info, -1))
            self.assertEqual(frame_at(info, 1250), frame)
            self.assertEqual(frame_at(info, 1999), fps * 2 - 1)
            self.assertIsNone(frame_at(info, 2000))

    def test_irregular_pts_despite_matching_average(self):
        # 只把中间一帧推迟 10ms，帧数、时长和平均帧率仍然吻合。
        path = self.generate('变帧率.mp4', 'color=blue:s=64x48:r=25:d=2',
                             '-vf', "settb=1/1000,setpts='PTS+if(eq(N,12),10,0)'",
                             '-fps_mode', 'vfr', '-enc_time_base', '1:1000', '-c:v', 'libx264', '-bf', '0')
        info = probe(path, 'video')
        self.assertEqual((info['frames'], info['fps']), (50, 25))
        self.assertFalse(info['cfr'])
        self.assertIsNone(frame_at(info, 1250))

    def test_alpha_channel_and_actual_transparency(self):
        path = self.root / '示意.png'
        picture = Image.new('RGBA', (32, 24), (0, 255, 0, 255))
        for opacity in (255, 254, 0):
            picture.putpixel((31, 23), (0, 255, 0, opacity))
            picture.save(path)
            info = probe(path, 'image')
            self.assertTrue(info['alpha_channel'])
            self.assertIs(info['transparent'], opacity < 255)
        movie = self.generate('透明.mov', 'color=blue@0.4:s=48x32:r=25:d=0.2,format=rgba',
                              '-c:v', 'qtrle')
        info = probe(movie, 'video')
        self.assertTrue(info['alpha_channel'])
        self.assertTrue(info['transparent'])
        self.assertFalse(info['has_audio'])

    def test_grayscale_alpha_at_original_precision(self):
        for fmt, size in (('ya8', 1), ('ya16be', 2)):
            opaque = (1 << (8 * size)) - 1
            for alpha in (opaque, opaque - 1):
                with self.subTest(fmt=fmt, alpha=alpha):
                    path = self.root / f'{fmt}-{alpha}.png'
                    pixels = bytearray(b'\xff' * (32 * 24 * size * 2))
                    pixels[-size:] = alpha.to_bytes(size, 'big')
                    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'rawvideo',
                                    '-pix_fmt', fmt, '-s', '32x24', '-i', 'pipe:0',
                                    '-frames:v', '1', '-pix_fmt', fmt, str(path)],
                                   input=pixels, check=True)
                    info = probe(path, 'image')
                    self.assertEqual(info['pixel_format'], fmt)
                    self.assertTrue(info['alpha_channel'])
                    self.assertIs(info['transparent'], alpha < opaque)

    def test_audio_and_wrong_input(self):
        audio = self.generate('对白.wav', 'sine=duration=1:sample_rate=48000')
        self.assertEqual(probe(audio, 'audio')['duration_ms'], 1000)
        with self.assertRaises(ValueError):
            probe(audio, 'video')
        disguised = self.root / '冒名.mp4'
        disguised.write_bytes(audio.read_bytes())
        with self.assertRaises(ValueError):
            probe(disguised, 'video')
        disguised.write_text('invalid', encoding='utf-8')
        with self.assertRaises(ValueError):
            probe(disguised, 'video')
