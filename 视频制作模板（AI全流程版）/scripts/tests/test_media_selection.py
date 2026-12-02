#!/usr/bin/env python3
"""镜头登记、旧命名回退和换版后的适配缓存回归。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from _common import EpisodeMedia, create_episode_dirs


class MediaSelectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / '制作项目' / '短片'
        self.ep = self.project / '02_执行' / '第01集'
        create_episode_dirs(self.ep)
        self.video_dir = self.ep / '资产' / '镜头视频'
        self.kf_dir = self.ep / '资产' / '关键帧'

    def write(self, name, data):
        (self.ep / name).write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')

    def tool(self, name, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / name), str(self.project), *args],
                              capture_output=True, text=True, encoding='utf-8')

    def test_explicit_files_and_exact_legacy_id(self):
        old = self.kf_dir / 'S02_01_v1.png'
        chosen = self.kf_dir / 'S02_01_v2.png'
        old.touch()
        chosen.touch()
        self.write('分镜.yaml', {'shots': [{'id': '镜头01', 'scene': 'SC02',
                                        'generation': {'keyframe_source': str(chosen.relative_to(self.ep))}}]})
        media = EpisodeMedia(self.ep)
        self.assertEqual(media.keyframe('镜头01'), str(chosen))
        chosen.unlink()
        self.assertEqual(media.keyframe('镜头01'), str(chosen))  # 上层须报缺失，不能改查旧图。
        other = self.video_dir / 'S01_02_01_OK.mp4'
        other.touch()
        self.assertIsNone(media.playback_video('镜头01'))
        valid = self.video_dir / 'S02_01_03_OK.mp4'
        valid.touch()
        self.assertEqual(media.playback_video('镜头01'), str(valid))
        missing = '资产/镜头视频/S02_01_02_OK.mp4'
        with self.assertRaisesRegex(ValueError, '不存在'):
            media.playback_video('镜头01', {'video_source': missing})
        self.write('状态.yaml', {'shots': [{'id': '镜头01', 'adopt': missing}]})
        with self.assertRaisesRegex(ValueError, '不存在'):
            EpisodeMedia(self.ep).playback_video('镜头01')
        self.write('状态.yaml', {'shots': [{'id': '镜头01', 'scene': 'SC02',
                                         'video': {'file': str(other.relative_to(self.ep))}}]})
        with self.assertRaisesRegex(ValueError, '另一个镜头'):
            EpisodeMedia(self.ep).playback_video('镜头01')

    def test_filelist_latest_preserves_selection(self):
        first = self.video_dir / 'S02_01_01_OK.mp4'
        second = self.video_dir / 'S02_01_02_OK.mp4'
        for path in (first, second, self.video_dir / 'S01_02_99_OK.mp4'):
            path.touch()
        selected = {'id': '镜头01', 'scene': 'SC02', 'adopt': str(first.relative_to(self.ep)),
                    'video': {'status': '已通过', 'file': str(second.relative_to(self.ep))}}
        self.write('状态.yaml', {'shots': [selected]})
        out = self.ep / 'filelist.txt'
        for args in ([], ['--latest']):
            result = self.tool('generate_filelist.py', *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(first.name, out.read_text(encoding='utf-8'))
        first.unlink()
        self.assertNotEqual(self.tool('generate_filelist.py', '--latest').returncode, 0)
        selected.pop('adopt')
        selected['video'].pop('file')
        self.write('状态.yaml', {'shots': [selected]})
        self.assertNotEqual(self.tool('generate_filelist.py').returncode, 0)
        self.assertEqual(self.tool('generate_filelist.py', '--latest').returncode, 0)
        self.assertIn(second.name, out.read_text(encoding='utf-8'))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), '需要 ffmpeg、ffprobe')
    def test_retake_force_and_mismatched_cache(self):
        src = self.video_dir / 'S01_01_02_OK.mp4'
        adj = self.video_dir / '镜头01_adj.mp4'
        source = str(src.relative_to(self.ep))
        def color(what):
            subprocess.run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi',
                            '-i', f'color=c={what}:s=160x90:r=24:d=2', '-c:v', 'libx264', str(src)], check=True)
        def timeline():
            return yaml.safe_load((self.ep / '时间轴.yaml').read_text(encoding='utf-8'))['shots'][0]
        def adjust(*args):
            result = self.tool('adjust_video_duration.py', *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout
        color('red')
        self.write('状态.yaml', {'shots': [{'id': '镜头01', 'adopt': source}]})
        self.write('时间轴.yaml', {'shots': [{'shot': '镜头01', 'video_adjustment': 'crop',
                                       'video_target_duration_s': 1, 'video_source': source}]})
        adj.write_bytes(b'stale')
        adjust()
        self.assertTrue(adj.is_file())
        self.assertEqual(EpisodeMedia(self.ep).playback_video('镜头01', timeline()), str(adj))
        self.assertIn('复用', adjust())
        self.assertIn('已适配', adjust('--force'))
        color('blue')
        with self.assertRaisesRegex(ValueError, '重新运行'):
            EpisodeMedia(self.ep).playback_video('镜头01', timeline())
        self.assertIn('已适配', adjust())
        self.assertEqual(timeline()['video_original'], source.replace(os.sep, '/'))
        item = timeline()
        item['video_target_duration_s'] = 1.5
        with self.assertRaisesRegex(ValueError, '重新运行'):
            EpisodeMedia(self.ep).playback_video('镜头01', item)
        self.write('时间轴.yaml', {'shots': [item]})
        self.assertIn('已适配', adjust())
        previous_output = adj.read_bytes()
        item = timeline()
        item['video_target_duration_s'] = 4  # 两秒原片仅靠裁剪不能成为四秒视频。
        self.write('时间轴.yaml', {'shots': [item]})
        result = self.tool('adjust_video_duration.py', '--force')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('未达到目标', result.stdout)
        self.assertEqual(adj.read_bytes(), previous_output)
        with self.assertRaisesRegex(ValueError, '重新运行'):
            EpisodeMedia(self.ep).playback_video('镜头01', timeline())
        src.unlink()
        self.assertNotEqual(self.tool('adjust_video_duration.py', '--force').returncode, 0)


    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), '需要 ffmpeg、ffprobe')
    def test_watermark_confirmation_tracks_reviewed_file(self):
        overview = self.project / '01_内容/剧集总览/剧集总览.yaml'
        overview.parent.mkdir(parents=True)
        overview.write_text('project: {main_aspect: "16:9"}', encoding='utf-8')
        self.write('分镜.yaml', {'shots': [{'id': '镜头01', 'scene': 'SC01', 'duration_s': 2}]})
        source = self.video_dir / 'S01_01_01_OK.mp4'
        other = self.video_dir / 'S01_01_02_OK.mp4'
        for video, color in [(source, 'blue'), (other, 'red')]:
            subprocess.run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi',
                            '-i', f'color=c={color}:s=160x90:r=24:d=2', '-c:v', 'libx264', str(video)], check=True)
        def adopt(video):
            self.write('状态.yaml', {'shots': [{'id': '镜头01', 'adopt': str(video.relative_to(self.ep))}]})
        qc = ['--only', 'aspect', '--output', '质检报告.yaml']
        confirm = ['--watermark-ok', '已查看镜头01首中尾抽帧和四角裁剪，画面通过审查']
        def check(args, expected):
            result = self.tool('quality_check.py', *args)
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
            return yaml.safe_load((self.ep / '质检报告.yaml').read_text(encoding='utf-8'))
        adopt(source)
        first = check(qc, 2)
        self.assertEqual(len(first['watermark_evidence']), 6)
        self.assertTrue(all(source.stem in path for path in first['watermark_evidence']))
        self.assertTrue(check(qc + confirm, 0)['pass'])
        self.assertTrue(check(qc, 0)['watermark_confirmed'])
        adopt(other)
        check(qc + confirm, 1)  # 前一次的人审不能确认新选的文件。
        second = check(qc, 2)
        self.assertFalse(second['watermark_confirmed'])
        self.assertTrue(all(other.stem in path for path in second['watermark_evidence']))

        # 将项目改为竖屏，横版素材发生真实画幅错误。水印可单独确认，整份报告仍应失败。
        overview.write_text('project: {main_aspect: "9:16"}', encoding='utf-8')
        technical = check(qc, 2)
        self.assertTrue(technical['items']['镜头01']['issues'])
        result = self.tool('quality_check.py', *qc, *confirm)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('修复后重跑质检', result.stdout)
        reviewed = yaml.safe_load((self.ep / '质检报告.yaml').read_text(encoding='utf-8'))
        self.assertTrue(reviewed['watermark_confirmed'])
        self.assertFalse(reviewed['pass'])


if __name__ == '__main__':
    unittest.main()
