"""同一部临时作品中验收创作提示词、采用版本和精确依赖。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import yaml

from muxia import creative, project, prompts, stages


class CreativeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "旧站房"
        project.init_project(self.root)
        project.add_episode(self.root, "EP01")
        self.ep = self.root / "分集/EP01"
        self.inputs = self.ep / "提示词/创作任务.yaml"
        self.story = {
            "shots": [
                {"id": "SH01", "scene": "站房", "picture": {"method": "capture", "intent": "望向窗外"}},
                {"id": "SH02", "scene": "站台", "picture": {"method": "generate", "intent": "固定远景"},
                 "planned_duration_s": 4, "transition_in": {"from": "SH01", "kind": "eyeline_cut"}},
            ],
            "sound_cues": [
                {"id": "BG01", "kind": "music", "source": "generate", "owner": "music", "intent": "弦乐为对白留白",
                 "span": {"from_shot": "SH01", "through_shot": "SH02"}},
                {"id": "FX01", "kind": "effect", "source": "generate", "intent": "钥匙碰木桌一次",
                 "start": {"shot": "SH02", "offset_s": 3}},
            ],
        }
        self.write(self.ep / "分镜.yaml", self.story)
        self.img = {"id": "I01", "kind": "image", "brief": "傍晚的站牌", "exact_text": ["东站"],
                    "target": {"mode": "generic"}}
        self.video = {"id": "V01", "kind": "video", "shot_ids": ["SH02"],
                      "references": [{"role": "first_frame", "task": "I01"}], "target": {"mode": "generic"}}
        self.music = {"id": "M01", "kind": "music", "cue_ids": ["BG01"], "target": {"mode": "generic"}}
        self.fx = {"id": "F01", "kind": "music", "cue_ids": ["FX01"], "target": {"mode": "generic"}}
        self.tasks(self.img, self.video, self.music, self.fx)
        self.run = stages.open_stage(self.root, "04", "EP01")["run_id"]
        stages.answer_stage(self.root, self.run, "human", "我来定稿", "EP01")

    def write(self, path, value):
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(yaml.safe_dump(value, sort_keys=False, allow_unicode=True), encoding="utf-8")

    def tasks(self, *rows):
        self.write(self.inputs, {"tasks": list(rows)})

    def export(self, task):
        return creative.export_sheet(self.root, "EP01", self.run, task)

    def adopt(self, task):
        sheet = self.export(task)
        return creative.adopt(self.root, "EP01", self.run, task, sheet["sha256"], "human")

    def pending(self):
        return creative.check(self.root, "EP01", project.open_record(self.root, "EP01"))

    def test_dawn_change_and_pinned_or_planned_first_frame(self):
        preview = self.export("V01")
        body = (self.root / preview["path"]).read_text(encoding="utf-8")
        self.assertIn("傍晚的站牌", body)
        self.assertIn("实图待交", body)
        i1 = self.adopt("I01")
        v1 = self.adopt("V01")
        m1 = self.adopt("M01")
        f1 = self.adopt("F01")
        self.assertEqual(self.pending(), [])
        raw = (self.root / v1["path"]).read_bytes()
        self.assertIn("东站", (self.root / i1["path"]).read_text(encoding="utf-8"))
        self.assertNotIn("禁止文字", (self.root / i1["path"]).read_text(encoding="utf-8"))
        self.img["brief"] = "清晨的站牌"
        self.tasks(self.img, self.video, self.music, self.fx)
        self.assertEqual({row["task"] for row in self.pending()}, {"V01", "I01"})
        self.assertFalse(self.export("V01")["ready"])
        i2 = self.adopt("I01")
        self.assertNotEqual(i1["sha256"], i2["sha256"])
        self.assertEqual([row["task"] for row in self.pending()], ["V01"])
        v2 = self.adopt("V01")
        self.assertEqual((self.root / v1["path"]).read_bytes(), raw)
        self.assertNotEqual(v1["sha256"], v2["sha256"])
        self.assertEqual(self.export("M01")["sha256"], m1["sha256"])
        self.assertEqual(self.export("F01")["sha256"], f1["sha256"])
        self.assertEqual(self.pending(), [])
        self.video["references"][0]["sha256"] = i1["sha256"]
        self.tasks(self.img, self.video, self.music, self.fx)
        invalid = self.export("V01")
        self.assertFalse(invalid["ready"])
        with self.assertRaises(ValueError):
            creative.adopt(self.root, "EP01", self.run, "V01", invalid["sha256"], "human")

    def test_series_fields_and_authored_copy(self):
        series = {"characters": {"C01": {"name": "甲", "appearance": "蓝衣"},
                                 "C02": {"name": "乙", "appearance": "白衣"}}, "world": {}, "facts": {}}
        book = self.root / "系列设定/系列设定.yaml"
        self.write(book, series)
        self.img["series_refs"] = [{"group": "characters", "id": "C01"}]
        self.img["prompt_text"] = "画面上只有一块站牌。\n牌面文字为东站。"
        self.tasks(self.img)
        first = self.adopt("I01")
        copy = (self.root / first["path"]).read_text(encoding="utf-8")
        self.assertIn("```text\n" + self.img["prompt_text"] + "\n```", copy)
        self.assertIn("蓝衣", copy)
        self.assertNotIn("白衣", copy)
        series["characters"]["C02"]["appearance"] = "绿衣"
        self.write(book, series)
        self.assertEqual(self.export("I01")["sha256"], first["sha256"])
        series["characters"]["C01"]["appearance"] = "紫衣"
        self.write(book, series)
        self.assertEqual([x["task"] for x in self.pending()], ["I01"])
        self.img["prompt_text"] = "只写西站。"
        self.tasks(self.img)
        self.assertFalse(self.export("I01")["ready"])

    def test_standalone_authored_prompt_keeps_series_basis_in_version_diff(self):
        from muxia import changes
        path = self.root/"系列设定/系列设定.yaml"
        series = {"characters":{"C":{"name":"兰","appearance":"蓝衣"}},"world":{},"facts":{}}
        self.write(path,series)
        self.tasks({"id":"I","kind":"image","prompt_text":"按角色卡画站台照",
                    "series_refs":[{"group":"characters","id":"C"}],"target":{"mode":"generic"}})
        first = self.adopt("I")
        original = (self.root/first["path"]).read_bytes()
        self.assertIn("蓝衣",original.decode())
        series["characters"]["C"]["appearance"] = "红衣"
        self.write(path,series)
        diff = changes.compare(self.root,"EP01","image","I")["diff"]
        self.assertIn("-系列创作依据　兰、蓝衣",diff)
        self.assertIn("+系列创作依据　兰、红衣",diff)
        self.assertEqual((self.root/first["path"]).read_bytes(),original)

    def test_single_effect_owner_cross_music_voice_and_video(self):
        voice = self.ep / "提示词/语音任务.yaml"
        self.write(voice, {"tasks": [{"id": "A01", "cue_ids": ["FX01"], "target": {"mode": "generic"}}]})
        for load in (lambda: self.export("F01"), lambda: prompts.load_voice(self.root, "EP01", task_id="A01")):
            with self.assertRaisesRegex(ValueError, "主责"):
                load()
        self.assertTrue(self.export("I01")["ready"])
        self.tasks(self.img, self.music)
        self.assertTrue(prompts.load_voice(self.root, "EP01", task_id="A01")["A01"]["ready"])
        self.tasks(self.music, {**self.music, "id": "M02"})
        with self.assertRaisesRegex(ValueError, "主责"):
            self.export("M01")
        self.tasks(self.music, {**self.video, "cue_ids": ["BG01"]}, self.img)
        with self.assertRaises(ValueError):
            self.export("V01")

    def test_source_check_stage_receipt_and_historical_review(self):
        original = self.adopt("I01")
        entry = project.open_record(self.root, "EP01")
        run = entry["stage_runs"][0]
        raw = (self.root / original["path"]).read_bytes()
        receipt = {"path": original["path"], "sha256": original["sha256"], "size_bytes": len(raw)}
        creative.finish_sheet(self.root, entry, run, receipt, "human")
        self.assertEqual(len(entry["creative_adoptions"]), 1)
        self.img["brief"] = "晨雾中的站台"
        self.tasks(self.img)
        with self.assertRaises(ValueError):
            creative.finish_sheet(self.root, entry, run, receipt, "human")
        creative.finish_sheet(self.root, entry, {**run, "stage": "07"}, receipt, "human")
        entry["creative_adoptions"][0]["source_sha256"] = "a" * 64
        self.assertTrue(any("来源摘要" in row["reason"] for row in creative.check(self.root, "EP01", entry)))
        with self.assertRaisesRegex(ValueError, "来源"):
            creative.finish_sheet(self.root, entry, {**run, "stage": "07"}, receipt, "human")

    def test_platform_and_real_provider_evidence_only(self):
        self.img["target"] = {"mode": "platform", "platform": "本地样例", "model": "图像一型", "entry": "画面栏",
                              "prepared_text": "清晨旧站，牌子准确写着东站。", "verified_against": "本轮测试界面说明"}
        self.img["provider"] = {"name": "craft-image-prompts", "sha256": "a" * 64,
                                "resources": ["SKILL.md", "references/capabilities.md"]}
        self.tasks(self.img)
        draft = self.export("I01")
        self.assertFalse(draft["ready"])
        self.img["target"]["basis_sha256"] = draft["basis_sha256"]
        self.tasks(self.img)
        signed = self.export("I01")
        self.assertTrue(signed["ready"])
        self.assertIn("craft-image-prompts", (self.root / signed["path"]).read_text(encoding="utf-8"))
        self.img["target"]["prepared_text"] = "西站"
        self.tasks(self.img)
        stale = self.export("I01")
        self.assertFalse(stale["ready"])
        self.img["target"]["basis_sha256"] = stale["basis_sha256"]
        self.tasks(self.img)
        self.assertFalse(self.export("I01")["ready"])
        self.img["provider"]["name"] = "craft-video-prompts"
        self.tasks(self.img)
        with self.assertRaisesRegex(ValueError, "专业包"):
            self.export("I01")
