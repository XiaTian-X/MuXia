#!/usr/bin/env python3
"""交付检查必须尊重整集报告和实际质检进程的退出码。"""
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from pre_deliver_check import (
    check_av_sync, check_final_record_truth, check_quality, check_av_match_quality,
    delivery_version, run_quality_script,
)


class DeliveryQualityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.ep = self.project / '02_执行/第01集'
        self.ep.mkdir(parents=True)

    def test_global_failure_without_per_shot_failures(self):
        report = self.ep / '质检报告.yaml'
        data = {'pass': False, 'watermark_confirmed': False, 'items': {'镜头01': {'issues': []}}}
        report.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')
        self.assertTrue(any('水印' in reason for reason in check_quality(self.project, self.ep)))
        data.update({'pass': True, 'watermark_confirmed': True})
        report.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')
        self.assertEqual(check_quality(self.project, self.ep), [])
        report.write_text('items: {}\n', encoding='utf-8')
        self.assertTrue(check_quality(self.project, self.ep))

    def test_single_shot_report_cannot_certify_episode(self):
        report = self.ep / '质检报告.yaml'
        report.write_text(yaml.safe_dump({'pass': True, 'shot_filter': '镜头01'}), encoding='utf-8')
        self.assertTrue(any('整集质检' in reason for reason in check_quality(self.project, self.ep)))

    def test_declared_final_version_controls_both_probes(self):
        folder = self.ep / '成片'
        folder.mkdir()
        first = folder / 'cut_v1.mp4'
        second = folder / 'cut_v2.mp4'
        for file, timestamp in ((first, 100), (second, 200)):
            file.touch()
            os.utime(file, (timestamp, timestamp))
        self.assertTrue(check_av_sync(self.ep))  # 无登记且有多个文件
        record = folder / '成片记录.yaml'
        versions = [{'version': 'v1', 'file': '成片/cut_v1.mp4', 'duration_s': 3, 'fps': 30},
                    {'version': 'v2', 'file': 'cut_v2.mp4', 'duration_s': 8, 'fps': 24}]
        record.write_text(yaml.safe_dump({'latest_version': 'v1', 'versions': versions}), encoding='utf-8')
        (self.ep / '时间轴.yaml').write_text('total_duration_s: 3', encoding='utf-8')
        probe_data = {'format': {'duration': 3},
                      'streams': [{'codec_type': 'video', 'width': 1280, 'height': 720,
                                   'r_frame_rate': '30/1'}]}
        with patch('subprocess.run', return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps(probe_data))) as probe:
            self.assertEqual(check_av_sync(self.ep), [])
            self.assertEqual(check_final_record_truth(self.ep), [])
        self.assertEqual([Path(call.args[0][-1]) for call in probe.call_args_list], [first, first])

        record.write_text(yaml.safe_dump({'latest_version': 'v3', 'versions': versions}), encoding='utf-8')
        self.assertTrue(check_av_sync(self.ep))
        self.assertTrue(check_final_record_truth(self.ep))
        versions[0]['status'] = '当前版本'
        record.write_text(yaml.safe_dump({'versions': versions}), encoding='utf-8')
        self.assertEqual(delivery_version(self.ep)[0], first)
        first.unlink()
        self.assertTrue(check_av_sync(self.ep))
        self.assertTrue(check_final_record_truth(self.ep))  # 不能改取仍存在的第二版
        record.unlink()
        self.assertEqual(delivery_version(self.ep), (second, None))

    def test_missing_ffprobe_fails_actual_subprocess(self):
        (self.ep / '时间轴.yaml').write_text('shots: []\n', encoding='utf-8')
        # Python 通过 sys.executable 的绝对路径启动，子进程真的找不到 ffprobe。
        with patch.dict(os.environ, PATH=str(self.project / 'empty-bin')):
            issues = check_av_match_quality(self.project, self.ep, run_quality=True)
        self.assertTrue(any('exit 1' in issue for issue in issues), issues)
        self.assertTrue(any('ffprobe' in issue for issue in issues), issues)

    def test_failure_after_zero_summary(self):
        folder = self.project / 'scripts'
        folder.mkdir()
        (folder / 'test_checker.py').write_text('print("FAIL 0 项")\nraise SystemExit(1)\n', encoding='utf-8')
        with patch('pre_deliver_check.TEMPLATE_DIR', str(self.project)):
            issues, _ = run_quality_script('test_checker.py', self.project, self.ep.name)
        self.assertTrue(any('exit 1' in issue for issue in issues))


if __name__ == '__main__':
    unittest.main()
