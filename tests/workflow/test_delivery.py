"""用临时合成的成片核对审查、渠道交付、历史签核与复盘。"""
import hashlib
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import yaml

from muxia import delivery, media, project, render, stages, storage


class DeliveryWorkflow(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "回声"
        project.init_project(self.root)
        project.add_episode(self.root, "EP01")
        self.ep = self.root / "分集/EP01"
        self.relative = "分集/EP01/交付/手剪/成片.mp4"
        self.file = self.root / self.relative
        self.file.parent.mkdir(parents=True)
        self.seven = self.start("07")
        self.eight = self.start("08")
        self.nine = self.start("09")

    def start(self, phase, actor="human"):
        run = stages.open_stage(self.root, phase, "EP01")["run_id"]
        stages.answer_stage(self.root, run, actor, "按本轮分工审查与登记。", "EP01")
        return run

    def movie(self, path=None, color="blue", audio=True):
        path = path or self.file
        args = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
                f"color={color}:size=64x48:rate=25"]
        if audio:
            args += ["-f", "lavfi", "-i", "sine=frequency=640:sample_rate=48000"]
        args += ["-t", "0.4", "-c:v", "libx264", "-pix_fmt", "yuv420p"]
        if audio:
            args += ["-c:a", "aac"]
        subprocess.run([*args, str(path)], check=True)
        return path

    def observe(self, version="v1", path=None, **changes):
        params = dict(reviewer="human", decided_by="human", verdict="approve",
                      picture_evidence="测试者核对片头色块和片尾停帧。", sound_evidence="测试者记录声音起止与画面落点。",
                      edit_note="已交回并确认手剪时间线第1版。")
        return delivery.review(self.root, "EP01", self.seven, version, path or self.relative, **(params | changes))

    def prepare(self, review_id, channel="样例频道", **kwargs):
        return delivery.prepare(self.root, "EP01", self.eight, review_id, channel, "清晨的站台",
                                "本集公开说明", "human", **kwargs)

    def publish(self, package, receipt="public-post-1"):
        return delivery.record_publication(self.root, "EP01", self.eight, package, receipt, "human")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "实际成片需要 FFmpeg 与 ffprobe")
    def test_manual_roundtrip_channel_requirements_and_retro(self):
        self.movie()
        approval = self.observe(reviewer="ai")
        self.assertEqual(approval["reviewer"], "ai")
        self.assertEqual(approval["binding"], "independent")
        self.assertNotIn("edit_sha256", approval)
        self.assertEqual(approval["decided_by"], "human")
        self.assertEqual(approval["candidate"]["sha256"], hashlib.sha256(self.file.read_bytes()).hexdigest())
        self.assertEqual(approval["technical"]["width"], 64)
        self.assertEqual(approval["technical"]["audio_codec"], "aac")
        self.assertTrue(approval["technical"]["decoded"])
        self.assertEqual(self.observe(reviewer="ai"), approval)
        original = (self.root / approval["path"]).read_bytes()
        stages.finish_stage(self.root, self.seven, approval["path"], "EP01", "human")
        waiting = self.prepare(approval["id"], required_signer="发行负责人甲", rights_required=True)
        self.assertEqual(waiting["status"], "awaiting_clearance")
        self.assertEqual(self.prepare(approval["id"])["status"], "awaiting_clearance")
        with self.assertRaisesRegex(ValueError, "缺"):
            self.publish(waiting["id"])
        cover = "分集/EP01/交付/封面.png"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=red:size=16x16",
                        "-frames:v", "1", str(self.root / cover)], check=True)
        package = self.prepare(approval["id"], signoff="甲的签核单 S-1", rights_evidence="权利证明 R-8", cover=cover)
        other = self.prepare(approval["id"], channel="另一个渠道")
        self.assertEqual(other["status"], "ready")
        packed = self.root / package["path"]
        self.assertEqual((packed.parent / package["movie_file"]).read_bytes(), self.file.read_bytes())
        self.assertEqual((packed.parent / "封面.png").read_bytes(), (self.root / cover).read_bytes())
        self.assertEqual(storage.read_yaml(packed)["movie_sha256"], approval["candidate"]["sha256"])
        # YAML 序列化工具重新排列映射键不应修改已导出的不可变报告/渠道材料。
        ledger = self.ep / "交付登记.yaml"
        ledger.write_text(yaml.safe_dump(storage.read_yaml(ledger), allow_unicode=True, sort_keys=True), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.publish(package["id"], "https://example.test/post?token=synthetic")
        with self.assertRaises(ValueError):
            self.publish(package["id"], "https://user:pass@example.test/post")
        receipt = self.publish(package["id"], "https://example.test/post/123")
        self.assertEqual(self.publish(package["id"], "https://example.test/post/123"), receipt)
        self.assertEqual(receipt["package_id"], package["id"])
        retro = delivery.retrospect(self.root, "EP01", self.nine, receipt["id"], "评论摘录 F-1",
                                    "两条评论提到第一句太轻。", "下集试一版更近的收音。", "human")
        self.assertEqual(retro["publication_id"], receipt["id"])
        self.assertEqual((self.root / approval["path"]).read_bytes(), original)
        self.assertEqual(delivery.check(self.root, "EP01"), [])
        self.assertEqual(project.open_record(self.root, "EP01")["stage_runs"][2]["status"], "进行中")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "实际成片需要 FFmpeg 与 ffprobe")
    def test_replacement_technical_failures_and_idempotent_recovery(self):
        self.movie()
        saved = storage.atomic_write
        def fail_ledger(path, raw):
            if path.name == "交付登记.yaml":
                raise OSError("模拟登记写失败")
            saved(path, raw)
        with patch.object(storage, "atomic_write", side_effect=fail_ledger):
            with self.assertRaises(OSError):
                self.observe()
        self.assertFalse((self.ep / "交付登记.yaml").exists())
        self.assertFalse(list((self.ep / "交付/登记").glob("*.yaml")))
        first = self.observe()
        pack = self.prepare(first["id"])
        pending = self.observe(verdict="revise", picture_evidence="需替换最后一帧。")
        self.assertNotEqual(pending["id"], first["id"])
        with self.assertRaises(ValueError):
            self.prepare(first["id"])
        confirmed = self.observe()
        self.assertEqual(confirmed["previous_review"], pending["id"])
        self.assertNotEqual(confirmed["id"], first["id"])
        self.assertEqual(self.observe()["id"], confirmed["id"])
        self.movie(color="red")
        with self.assertRaisesRegex(ValueError, "版本号"):
            self.observe()
        changed = self.observe(version="v2")
        self.assertNotEqual(first["candidate"]["sha256"], changed["candidate"]["sha256"])
        with self.assertRaises(ValueError):
            self.publish(pack["id"])
        pack2 = self.prepare(changed["id"])
        package_file = (self.root / pack2["path"]).parent / pack2["movie_file"]
        package_file.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "成片或封面"):
            self.publish(pack2["id"])
        self.file.write_bytes(b"damaged actual video")
        with self.assertRaisesRegex(ValueError, "ffprobe"):
            self.observe(version="v3")
        self.assertTrue(delivery.check(self.root, "EP01"))
        self.movie(audio=False)
        with self.assertRaisesRegex(ValueError, "音频流"):
            self.observe(version="silent")
        silent = self.observe(version="silent", silent=True, sound_evidence="作者确认本版有意无音轨。")
        self.assertNotIn("audio_codec", silent["technical"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "实际粗剪需要 FFmpeg 与 ffprobe")
    def test_roughcut_and_changed_selected_inputs(self):
        five, six = self.start("05"), self.start("06")
        material = self.ep / "素材"
        material.mkdir()
        self.movie(material / "A.mp4")
        self.movie(material / "B.mp4", color="red")
        (self.ep / "分镜.yaml").write_text(
            "shots: [{id: SH01, scene: S, picture: {method: capture, intent: 站台}}]\n", encoding="utf-8")
        for asset in ("A", "B"):
            media.register(self.root, "EP01", five, asset, "v1", f"分集/EP01/素材/{asset}.mp4", "capture", shot="SH01")
        media.select(self.root, "EP01", six, "picture", "SH01", "A", "v1", "human")
        edit = {"timebase": "ms", "placements": [
            {"id": "P1", "asset": "A", "version": "v1", "stream": "video", "track": "V1",
             "source_in_ms": 0, "source_out_ms": 360, "timeline_ms": 0, "object": "SH01", "selection": "picture"}]}
        (self.ep / "剪辑.yaml").write_bytes(project._record_bytes(edit))
        candidate = render.roughcut(self.root, "EP01", six, 64, 48, 25)
        checked = self.observe(path=candidate["path"], edit_note=None)
        self.assertEqual(checked["source"], "roughcut")
        self.assertEqual(self.prepare(checked["id"])["movie_sha256"], candidate["sha256"])
        media.select(self.root, "EP01", six, "picture", "SH01", "B", "v1", "human")
        self.assertTrue(delivery.check(self.root, "EP01"))
        with self.assertRaisesRegex(ValueError, "选条"):
            self.prepare(checked["id"])
        with self.assertRaisesRegex(ValueError, "选条"):
            self.observe(path=candidate["path"], version="v2", edit_note=None)

    def test_scope_and_public_receipt_boundary(self):
        with self.assertRaises(ValueError):
            delivery.review(self.root, "EP01", self.eight, "V1", self.relative, "human", "human", "approve",
                            "画面", "声音", edit_note="稿")
        with self.assertRaises(ValueError):
            self.observe(path="分集/EP02/交付/外集影片.mp4")
        with self.assertRaises(ValueError):
            self.observe(decided_by="ai")
        for link in ("https://example.test/a#key", "https://127.0.0.1/key", "/tmp/private-name", "opaque?key=value"):
            with self.subTest(link=link), self.assertRaises(ValueError):
                delivery._public_locator(link, receipt=True)
        with self.assertRaises(ValueError):
            delivery.retrospect(self.root, "EP01", self.nine, "f" * 64, "内部摘录", "实际观察", "试一次", "human")

    def mock_review(self, **changes):
        self.file.write_bytes(b'fictional movie')
        info = dict(container='mp4', duration_ms=1000, video_codec='h264', width=16, height=16,
                    fps='25', decoded=True)
        with patch.object(delivery, '_technical', return_value=info):
            return self.observe(silent=True, **changes)

    def test_latest_review_by_bytes_and_package_reapproval(self):
        first = self.mock_review(verdict='revise')
        renamed = self.relative.replace('成片.mp4', '已核.mp4')
        (self.root / renamed).write_bytes(self.file.read_bytes())
        approved = self.mock_review(version='v2', path=renamed)
        self.assertEqual(approved['previous_review'], first['id'])
        self.assertEqual(delivery.check(self.root, 'EP01'), [])
        with self.assertRaisesRegex(ValueError, '最近一次'):
            stages.finish_stage(self.root,self.seven,first['path'],'EP01','human')
        package = self.prepare(approved['id'])
        renewed = self.mock_review(version='v2', path=renamed, picture_evidence='复核末帧')
        problems = delivery.check(self.root, 'EP01')
        self.assertEqual([p['path'] for p in problems], [package['path']])
        self.prepare(renewed['id'], required_signer='甲')
        self.assertIn('签核', str(delivery.check(self.root, 'EP01')))
        self.prepare(renewed['id'], signoff='甲的签核记录')
        self.assertEqual(delivery.check(self.root, 'EP01'), [])

    def test_can_finish_waiting_material_but_not_previously_ready_package(self):
        review = self.mock_review()
        ready = self.prepare(review['id'])
        waiting = self.prepare(review['id'], rights_required=True)
        with self.assertRaisesRegex(ValueError, '权利'):
            stages.finish_stage(self.root,self.eight,ready['path'],'EP01','human')
        stages.finish_stage(self.root,self.eight,waiting['path'],'EP01','human')

    def test_retrospective_interrupted_lesson_requires_recovery_preserving_original(self):
        review = self.mock_review()
        series = self.root / '系列设定/系列设定.yaml'
        series.parent.mkdir(exist_ok=True)
        raw = b'# handwritten\ncharacters: {}\nworld: {}\nfacts: {}\n'
        series.write_bytes(raw)
        def submit():
            return delivery.retrospect(self.root,'EP01',self.nine,None,'回看笔记','开头偏长','缩短',
                                       'human',review_id=review['id'],lesson='开场留两秒')
        write = storage.atomic_write
        def stop(path, data):
            if path.resolve() == series.resolve():
                raise OSError('中断')
            write(path,data)
        with patch.object(storage,'atomic_write',side_effect=stop), self.assertRaises(OSError):
            submit()
        self.assertEqual(series.read_bytes(), raw)
        self.assertIn('尚未写入', str(delivery.check(self.root, 'EP01')))
        ledger = delivery._ledger(self.root, 'EP01')[1]
        item = ledger['events'][-1]
        name = delivery._artifact_name('EP01',item)
        with self.assertRaisesRegex(ValueError,'尚未写入'):
            stages.finish_stage(self.root,self.nine,name,'EP01','human')
        (self.ep/'普通总结.md').write_text('本集已复盘',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'尚未写入'):
            stages.finish_stage(self.root,self.nine,'分集/EP01/普通总结.md','EP01','human')
        self.assertEqual(submit(), submit())
        backup = self.root/'private/系列设定原稿'/f'{hashlib.sha256(raw).hexdigest()}.yaml'
        self.assertEqual(backup.read_bytes(),raw)
        self.assertEqual(delivery.check(self.root,'EP01'),[])
        edited = storage.read_yaml(series)
        edited['lessons'][0]['text'] = '人工更新的时长'
        series.write_bytes(project._record_bytes(edited))
        with self.assertRaisesRegex(ValueError,'其他文字'):
            submit()
        self.assertEqual(storage.read_yaml(series),edited)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "手剪成片核对需要 FFmpeg 与 ffprobe")
    def test_manual_external_provenance_vs_original_handoff_after_swap(self):
        self.movie(color="red")
        with self.assertRaisesRegex(ValueError, "版本及来源"):
            self.observe(edit_note=None)
        external = self.observe(version="外部初版", edit_note="外部剪辑项目 R，导出 A 红片。")
        self.assertEqual(external["binding"], "independent")
        self.assertEqual(self.prepare(external["id"])["binding"], "independent")
        material = self.ep / "素材"
        material.mkdir()
        (self.ep / "分镜.yaml").write_text(
            "shots: [{id: SH01, scene: S, picture: {method: capture, intent: 站台}}]\n", encoding="utf-8")
        shutil.copyfile(self.file, material / "A.mp4")
        self.movie(material / "B.mp4", color="blue")
        five, six = self.start("05"), self.start("06")
        for asset in ("A", "B"):
            media.register(self.root, "EP01", five, asset, "v1", f"分集/EP01/素材/{asset}.mp4", "capture", shot="SH01")
        media.select(self.root, "EP01", six, "picture", "SH01", "A", "v1", "human")
        # 即使旧剪辑器没有写 selection 字段，原交接件中 A 对应的选条也应受到保护。
        edit = {"timebase": "ms", "placements": [
            {"id": "P1", "asset": "A", "version": "v1", "stream": "video", "track": "V1",
             "source_in_ms": 0, "source_out_ms": 400, "timeline_ms": 0}]}
        (self.ep / "剪辑.yaml").write_bytes(project._record_bytes(edit))
        handoff = media.handoff(self.root, "EP01", six)
        linked = self.observe(version="A手剪", handoff=handoff["path"], edit_note="剪辑师确认按原交接表 A 导出。")
        self.assertEqual(linked["binding"], "handoff")
        self.assertEqual(linked["handoff"]["sha256"], handoff["sha256"])
        media.select(self.root, "EP01", six, "picture", "SH01", "B", "v1", "human")
        with self.assertRaisesRegex(ValueError, "选条"):
            self.prepare(linked["id"])
        with self.assertRaisesRegex(ValueError, "选条"):
            self.observe(version="误作B", handoff=handoff["path"], edit_note="声明来自该交接件。")
        with self.assertRaisesRegex(ValueError, "版本及来源"):
            self.observe(version="误作B", edit_note=None)
        new = self.observe(version="外部红片", edit_note="外部单独输出的版次。")
        self.assertEqual(new["binding"], "independent")
        self.assertNotIn("edit_sha256", new)
        self.assertEqual(self.prepare(new["id"])["binding"], "independent")
        # 没有真实交接依据时，换一个源内路径也不能冒充已核对。
        with self.assertRaisesRegex(ValueError, "原始的手剪"):
            self.observe(version="假交接", handoff="分集/EP01/剪辑.yaml")
