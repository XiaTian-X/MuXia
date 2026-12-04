"""文字语音工单的资料边界、定向改稿和平台核对。"""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import yaml

from muxia import jobs, project, prompts, record_pack, stages, storage, views


class VoicePlanTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "旧站房"
        project.init_project(self.root)
        project.add_episode(self.root, "EP01")
        self.episode = self.root / "分集/EP01"
        self.work = self.episode / "提示词/语音任务.yaml"
        self.cards = self.root / "系列设定/声音卡.yaml"
        self.board = self.episode / "分镜.yaml"
        self.script = self.episode / "剧本.fountain"

    def write_yaml(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def tasks(self, *rows):
        self.write_yaml(self.work, {"tasks": list(rows)})

    def with_dialogue(self):
        self.script.write_bytes(("[[line:L17]]\r\n@旁白 (V.O.)\r\n(轻声)\r\n你回来了。[[私下批注]]\r\n\r\n"
                                 "[[line:L18]]\r\n@小林\r\n你回来了。\r\n第二句。\r\n"
                                 "[[line:L19]]\r\n@小林\r\n不相关。\r\n").encode("utf-8-sig"))
        self.write_yaml(self.cards, {"voices": {"V01": {"description": "略带沙哑", "language": "中文"},
                                                "V02": {"description": "声音明亮"}}})

    def with_cues(self):
        self.write_yaml(self.board, {
            "shots": [{"id": "SH01", "scene": "站房", "picture": {"method": "capture", "intent": "看窗外"}}],
            "sound_cues": [
                {"id": "FX01", "kind": "effect", "source": "generate", "owner": "audio",
                 "intent": "一枚钥匙碰木桌一次", "start": {"shot": "SH01", "offset_s": 3}},
                {"id": "BG01", "kind": "music", "source": "library"},
                {"id": "N01", "kind": "dialogue", "source": "video_native"},
                {"id": "D01", "kind": "dialogue", "source": "recorded", "line_ids": ["L17", "L18"]},
                {"id": "M01", "kind": "effect", "source": "generate", "owner": "music"},
            ],
        })

    def test_empty_project_and_safe_task_names(self):
        self.assertEqual(prompts.read_voice_cards(self.root), {})
        self.assertEqual(prompts.load_voice(self.root, "EP01"), {})
        for name in ("CON", "PrIvAtE", "LPT9", "personal", "local", "../A", "x/y", "X" * 65):
            with self.subTest(name=name), self.assertRaises(ValueError):
                prompts.validate_task_id(name)
        self.assertEqual(prompts.validate_task_id("T-1_x"), "T-1_x")
        self.tasks({"id": "A", "target": {"mode": "manual"}, "cue_ids": ["FX01"]},
                   {"id": "a", "target": {"mode": "manual"}, "cue_ids": ["FX02"]})
        with self.assertRaisesRegex(ValueError, "重复"):
            prompts.load_voice(self.root, "EP01", task_id="A")

    def test_clean_text_candidates_and_dependency_scope(self):
        self.with_dialogue()
        one = {"id": "A01", "target": {"mode": "manual"}, "lines": [{"line": "L17", "voice": "V01"}]}
        two = {"id": "A02", "target": {"mode": "generic"}, "lines": [
            {"line": "L17", "voice": "V01"}, {"line": "L18", "performance": "轻声，句尾收住"}]}
        self.tasks(one, two)
        before = prompts.load_voice(self.root, "EP01")
        original = self.script.read_bytes()
        rows = before["A02"]["lines"]
        self.assertEqual([row["text"] for row in rows], ["你回来了。", "你回来了。\n第二句。"])
        self.assertEqual(rows[0]["speaker"], "旁白 (V.O.)")
        self.assertEqual(rows[0]["directions"], [{"after_lines": 0, "text": "(轻声)"}])
        sheet = prompts.render_voice(before["A02"])
        self.assertIn("可复制的表演提示", sheet)
        self.assertIn("句尾收住", sheet)
        self.assertNotIn("私下批注", sheet)
        self.assertEqual(original, self.script.read_bytes())
        two["lines"][1]["performance"] = "把最后一个字收轻"
        self.tasks(one, two)
        after = prompts.load_voice(self.root, "EP01")
        self.assertEqual(before["A01"], after["A01"])
        self.assertNotEqual(before["A02"]["source_sha256"], after["A02"]["source_sha256"])
        self.script.write_bytes(original.replace("不相关。".encode(), "别处改稿。".encode()))
        self.assertEqual(after, prompts.load_voice(self.root, "EP01"))
        self.assertNotIn("可复制的表演提示", prompts.render_voice(before["A01"]))

    def test_fx_only_and_single_owner_and_order(self):
        self.with_cues()
        fx = {"id": "F1", "target": {"mode": "generic"}, "cue_ids": ["FX01"]}
        self.tasks(fx)
        task = prompts.load_voice(self.root, "EP01")["F1"]
        sheet = prompts.render_voice(task)
        self.assertIn("可复制的声音提示", sheet)
        self.assertIn("一枚钥匙碰木桌一次", sheet)
        self.assertIn("SH01 镜头开始后 3 秒起音", sheet)
        self.assertEqual(task["lines"], [])
        self.tasks(fx, {**fx, "id": "F2"})
        for scope in (None, "F1"):
            with self.assertRaisesRegex(ValueError, "主责"):
                prompts.load_voice(self.root, "EP01", task_id=scope)
        for cue in ("BG01", "M01", "N01", "无此事件"):
            self.tasks({**fx, "cue_ids": [cue]})
            with self.subTest(cue=cue), self.assertRaises(ValueError):
                prompts.load_voice(self.root, "EP01")
        self.with_dialogue()
        self.tasks({**fx, "cue_ids": ["D01"], "lines": [{"line": "L18"}, {"line": "L17"}]})
        with self.assertRaisesRegex(ValueError, "顺序"):
            prompts.load_voice(self.root, "EP01")
        self.tasks({**fx, "cue_ids": ["D01"], "lines": [{"line": "L17"}, {"line": "L18"}]})
        self.assertTrue(prompts.load_voice(self.root, "EP01")["F1"]["ready"])

    def test_platform_review_binds_actual_inputs_and_keeps_tts_clean(self):
        self.with_dialogue()
        target = {"mode": "platform", "platform": "内网工具", "model": "原型一", "entry": "网页"}
        task = {"id": "A01", "target": target, "lines": [{"line": "L17", "voice": "V01"}],
                "settings": ["使用单轨输出"], "reference": {"purpose": "核对语速", "status": "pending"},
                "provider": {"name": "craft-audio-prompts", "sha256": "a" * 64,
                             "resources": ["SKILL.md", "references/voice-and-performance.md"]}}
        self.tasks(task)
        pending = prompts.load_voice(self.root, "EP01")["A01"]
        self.assertFalse(pending["ready"])
        self.assertIn(pending["basis_sha256"], prompts.render_voice(pending))
        target.update(prepared_text="平台场景栏详细说明（不是朗读原词）", verified_against="测试界面说明第 3 项")
        self.tasks(task)
        draft = prompts.load_voice(self.root, "EP01")["A01"]
        self.assertFalse(draft["ready"])
        self.assertIn(target["prepared_text"], prompts.render_voice(draft))
        self.assertNotEqual(draft["basis_sha256"], pending["basis_sha256"])
        target["basis_sha256"] = draft["basis_sha256"]
        self.tasks(task)
        ready = prompts.load_voice(self.root, "EP01")["A01"]
        self.assertTrue(ready["ready"])
        self.assertEqual(ready["lines"][0]["text"], "你回来了。")
        self.assertIn(target["prepared_text"], prompts.render_voice(ready))
        self.assertNotEqual(ready["source_sha256"], pending["source_sha256"])
        for key in ("prepared_text", "verified_against"):
            old = target[key]
            target[key] += "（修改）"
            self.tasks(task)
            self.assertFalse(prompts.load_voice(self.root, "EP01")["A01"]["ready"])
            target[key] = old
        self.tasks(task)
        self.write_yaml(self.cards, {"voices": {"V01": {"description": "新声线"}}})
        stale = prompts.load_voice(self.root, "EP01")["A01"]
        self.assertFalse(stale["ready"])
        self.assertNotIn(target["prepared_text"], prompts.render_voice(stale))
        self.assertNotEqual(ready["basis_sha256"], stale["basis_sha256"])

    def test_targeted_loading_preserves_unfinished_other_tasks(self):
        self.with_cues()
        fx = {"id": "F1", "target": {"mode": "generic"}, "cue_ids": ["FX01"]}
        draft = {"id": "A", "target": {"mode": "platform"}, "lines": [{"line": "L999", "voice": "Missing"}]}
        self.tasks(fx, draft)
        self.assertEqual(list(prompts.load_voice(self.root, "EP01", task_id="F1")), ["F1"])
        with self.assertRaises(ValueError):
            prompts.load_voice(self.root, "EP01")
        board = yaml.safe_load(self.board.read_bytes())
        board["sound_cues"][1]["start"] = {"shot": "MISSING", "offset_s": 3}
        self.write_yaml(self.board, board)
        self.tasks(fx)
        self.assertTrue(prompts.load_voice(self.root, "EP01", task_id="F1")["F1"]["ready"])
        with self.assertRaisesRegex(ValueError, "落点"):
            prompts.load_voice(self.root, "EP01")
        self.with_dialogue()
        self.tasks({"id": "A1", "target": {"mode": "manual"}, "lines": [{"line": "L17", "voice": "V01"}]},
                   {"id": "A2", "target": {"mode": "manual"}, "lines": [{"line": "L999", "voice": "V02"}]})
        self.write_yaml(self.cards, {"voices": {"V01": {"description": "明亮"}, "V02": {"description": 22}}})
        self.assertEqual(list(prompts.load_voice(self.root, "EP01", task_id="A1")), ["A1"])
        with self.assertRaises(ValueError):
            prompts.load_voice(self.root, "EP01")

    def test_cannot_substitute_other_episode_script(self):
        project.add_episode(self.root, "EP02")
        other = self.root / "分集/EP02/剧本.fountain"
        other.write_text("[[line:L17]]\n@甲\n不是本集。", encoding="utf-8")
        self.script.symlink_to(other)
        self.tasks({"id": "T", "target": {"mode": "manual"}, "lines": [{"line": "L17"}]})
        with self.assertRaisesRegex(ValueError, "链接"):
            prompts.load_voice(self.root, "EP01", task_id="T")

    def test_model_exception_only_applies_to_official_grok_tts_dialogue(self):
        self.with_dialogue()
        rest = "https://api.x.ai/v1/tts"
        target = {"mode": "platform", "platform": "xAI", "entry": rest}
        task = {"id": "A", "target": target, "lines": [{"line": "L17"}]}
        for platform, entry in (("xAI", rest), ("Grok TTS", "POST " + rest), ("grok", "wss://api.x.ai/v1/tts")):
            self.tasks({**task, "target": {**target, "platform": platform, "entry": entry}})
            draft = prompts.load_voice(self.root, "EP01")["A"]
            self.assertFalse(draft["ready"])
            self.assertIn(f"目标　{platform} · {entry}", prompts.render_voice(draft))
        for invalid in ({"mode": "platform", "platform": "Grok"}, {"mode": "platform", "entry": rest},
                        {**target, "entry": "API"}, {**target, "entry": "https://api.x.ai/v1/realtime"},
                        {**target, "entry": rest + "?key=example"}, {**target, "platform": "其他平台"},
                        {**target, "model": ""}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                storage.validate_data({"tasks": [{**task, "target": invalid}]}, "voice-tasks.json")
        with self.assertRaisesRegex(ValueError, "model"):
            storage.validate_data({"tasks": [{"id": "FX", "target": target, "cue_ids": ["FX1"]}]}, "voice-tasks.json")
        for kind in ("image", "video", "music"):
            creative = {"id": "A", "kind": kind, "target": target, "brief": "测试"}
            if kind == "music":
                creative["cue_ids"] = ["BGM"]
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "model"):
                storage.validate_data({"tasks": [creative]}, "creative-tasks.json")
            creative["target"] = {**target, "model": "已有型号"}
            storage.validate_data({"tasks": [creative]}, "creative-tasks.json")

    def test_grok_hand_off_requires_review_and_preserves_exact_entry(self):
        self.with_dialogue()
        def start(stage):
            rid = stages.open_stage(self.root, stage, "EP01")["run_id"]
            stages.answer_stage(self.root, rid, "human", "我核对测试工单", "EP01")
            return rid

        four, five = start("04"), start("05")
        target = {"mode": "platform", "platform": "Grok", "entry": "wss://api.x.ai/v1/tts",
                  "prepared_text": "<soft>你回来了。</soft>", "verified_against": "示例核对记录"}
        task = {"id": "VO", "target": target, "language": "zh", "lines": [{"line": "L17"}]}
        self.tasks(task)
        draft = views.export_sheet(self.root, four, "voice", "EP01", task_id="VO")
        with self.assertRaisesRegex(ValueError, "核对"):
            stages.adopt_voice(self.root, "EP01", four, "VO", draft["sha256"], "human")
        target["basis_sha256"] = draft["basis_sha256"]
        self.tasks(task)
        ready = views.export_sheet(self.root, four, "voice", "EP01", task_id="VO")
        self.assertTrue(ready["ready"])
        stages.adopt_voice(self.root, "EP01", four, "VO", ready["sha256"], "human")
        params = (self.root, "EP01", five, "voice", "VO", ready["sha256"], "Grok", target["entry"],
                  "generate", "仅登记", "模拟本次授权")
        adapter = self.root.parent / "模拟配置.yaml"
        self.write_yaml(adapter, {"provider": "replicate", "account": "sample", "platform": "Grok",
                                  "entry": target["entry"], "kind": "voice", "model": "sample/voice",
                                  "extension": "mp3", "token_env": "UNUSED"})
        with self.assertRaisesRegex(ValueError, "独立型号"):
            jobs.prepare(*params, adapter=adapter)
        job = jobs.prepare(*params)
        self.assertEqual(job["status"], "prepared")
        with self.assertRaises(ValueError):
            jobs.prepare(*params[:7], target["entry"] + "?query=example", *params[8:], key="K02")
        archive = record_pack.pack_project(self.root)
        other = self.root.parent / "搬家"
        record_pack.restore_project(other, self.root / archive["path"])
        self.assertEqual(jobs.list_jobs(other, "EP01")["jobs"], [job])
        target["entry"] = "https://api.x.ai/v1/tts"
        self.tasks(task)
        self.assertFalse(prompts.load_voice(self.root, "EP01")["VO"]["ready"])
        with self.assertRaisesRegex(ValueError, "核对"):
            jobs.dispatch(self.root, "EP01", five, job["request_id"])

    def test_existing_named_model_snapshot_and_sheet_keep_original_digests(self):
        self.with_dialogue()
        target = {"mode": "platform", "platform": "旧工具", "model": "M1", "entry": "网页"}
        self.tasks({"id": "A", "target": target, "lines": [{"line": "L17"}]})
        task = prompts.load_voice(self.root, "EP01")["A"]
        self.assertEqual(task["source_sha256"], "2574189cb1350dc66cbe9d4aa3b423eeae73caf5cf8c67ded87f7e4784edb12d")
        self.assertEqual(hashlib.sha256(prompts.render_voice(task).encode()).hexdigest(),
                         "81fd784707a4914aee32eda64ba8876a4a04b78e649a18d88283a935b968f8e5")
