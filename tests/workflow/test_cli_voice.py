import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

from muxia import project, stages, views


CLI = Path(__file__).resolve().parents[2] / "scripts/muxia_cli.py"


class VoiceWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = self.work / "片场 Mei's"
        project.init_project(self.root)
        project.add_episode(self.root, "EP01")
        self.ep = self.root / "分集/EP01"
        self.script = self.ep / "剧本.fountain"
        self.original = ("[[line:L017]]\r\n@梅\r\n你回来了。[[机密导演笔记]]\r\n"
                         "[[line:L018]]\r\n@梅\r\n你回来了。\r\n").encode("utf-8-sig")
        self.script.write_bytes(self.original)
        (self.root / "系列设定").mkdir()
        (self.root / "系列设定/声音卡.yaml").write_text("voices: {V01: {description: 明亮清晰}}", encoding="utf-8")
        (self.ep / "提示词").mkdir()
        self.tasks = [
            {"id": "A01", "target": {"mode": "manual"}, "lines": [{"line": "L017", "voice": "V01"}]},
            {"id": "A02", "target": {"mode": "generic"}, "lines": [{"line": "L018", "voice": "V01"}]},
        ]
        self.save()
        self.run_id = stages.open_stage(self.root, "04", "EP01")["run_id"]

    def save(self):
        (self.ep / "提示词/语音任务.yaml").write_text(
            yaml.safe_dump({"tasks": self.tasks}, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, str(CLI), *map(str, args), "--json"], cwd=self.work,
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        reply = json.loads(result.stdout)
        return reply["data"] if ok else reply["error"]["message"]

    def export(self, task, ok=True):
        return self.cli("export", self.root, "--kind", "voice", "--episode", "EP01",
                        "--run", self.run_id, "--task", task, ok=ok)

    def adopt(self, task, sha, ok=True, decider="human"):
        return self.cli("voice", "adopt", self.root, "--episode", "EP01", "--task", task,
                        "--run", self.run_id, "--sha256", sha, "--decided-by", decider, ok=ok)

    def test_manual_and_generic_revision_move_saved_versions(self):
        self.export("A01", ok=False)
        self.assertFalse((self.ep / "工作单").exists())
        stages.answer_stage(self.root, self.run_id, "collaborative", "我提供原词，你排版，由我定",
                            "EP01", "对白与定稿", "整理工单", "human", "两版一起看")
        first, second = self.export("A01"), self.export("A02")
        manual = (self.root / first["path"]).read_text(encoding="utf-8")
        self.assertIn("你回来了。", manual)
        self.assertNotIn("导演笔记", manual)
        self.assertNotIn("L018", manual)
        self.adopt("A01", first["sha256"], ok=False, decider="ai")
        self.adopt("A01", first["sha256"])
        self.adopt("A02", second["sha256"])
        self.adopt("A01", first["sha256"])
        self.tasks[1]["lines"][0]["performance"] = "轻声，句尾收住"
        self.save()
        changed = self.cli("check", self.root)["pending"]
        self.assertEqual([item["task"] for item in changed], ["A02"])
        self.assertEqual(self.export("A01"), first)
        self.assertEqual(self.script.read_bytes(), self.original)
        self.adopt("A02", second["sha256"], ok=False)
        self.cli("stage", "finish", self.root, "--episode", "EP01", "--run", self.run_id,
                 "--artifact", second["path"], "--decided-by", "human", ok=False)
        revised = self.export("A02")
        receipt = self.cli("stage", "finish", self.root, "--episode", "EP01", "--run", self.run_id,
                           "--artifact", revised["path"], "--decided-by", "human")
        self.assertEqual(receipt["artifact"]["sha256"], revised["sha256"])
        self.assertNotIn("pending", self.cli("check", self.root))
        pack = self.cli("record", "pack", self.root)
        dest = self.work / "另一个片场"
        restored = self.cli("record", "restore", dest, "--archive", self.root / pack["path"])
        self.assertEqual(restored["artifact_checks"][0]["status"], "matched")
        adoptions = self.cli("status", dest, "--episode", "EP01")["voice_adoptions"]
        self.assertEqual([a["sha256"] for a in adoptions], [first["sha256"], second["sha256"], revised["sha256"]])
        for sheet in (first, second, revised):
            self.assertEqual(hashlib.sha256((dest / sheet["path"]).read_bytes()).hexdigest(), sheet["sha256"])
        self.assertEqual((dest / "分集/EP01/剧本.fountain").read_bytes(), self.original)

    def test_platform_adoption_requires_review_against_current_input(self):
        target = {"mode": "platform", "platform": "测试工作台", "model": "试音甲", "entry": "网页"}
        self.tasks[0]["target"] = target
        self.save()
        stages.answer_stage(self.root, self.run_id, "ai", "你按我选的入口整理并定稿", "EP01")
        draft = self.export("A01")
        self.assertFalse(draft["ready"])
        self.adopt("A01", draft["sha256"], ok=False, decider="ai")
        target.update(prepared_text="请使用明亮清晰的自然声线。", verified_against="虚构测试界面中的表演框")
        self.save()
        proof = self.export("A01")
        self.assertFalse(proof["ready"])
        target["basis_sha256"] = proof["basis_sha256"]
        self.save()
        prepared = self.export("A01")
        self.assertTrue(prepared["ready"])
        self.adopt("A01", prepared["sha256"], decider="ai")
        self.tasks[0]["lines"][0]["performance"] = "再轻一些"
        self.save()
        stale = self.export("A01")
        self.assertFalse(stale["ready"])
        self.assertNotIn(target["prepared_text"], (self.root / stale["path"]).read_text(encoding="utf-8"))
        self.adopt("A01", stale["sha256"], ok=False, decider="ai")

    def test_check_reports_modified_and_missing_adopted_sheet(self):
        stages.answer_stage(self.root, self.run_id, "human", "我确认人工台本", "EP01")
        receipt = self.export("A01")
        self.adopt("A01", receipt["sha256"])
        sheet = self.root / receipt["path"]
        sheet.write_text("演员的批注", encoding="utf-8")
        issue = self.cli("check", self.root)["pending"][0]
        self.assertEqual(issue["path"], receipt["path"])
        self.assertIn("批注", issue["reason"])
        self.assertEqual(sheet.read_text(encoding="utf-8"), "演员的批注")
        sheet.unlink()
        self.assertIn("缺失", self.cli("check", self.root)["pending"][0]["reason"])

    def test_check_reports_wrong_source_on_intact_adopted_sheet(self):
        stages.answer_stage(self.root, self.run_id, "human", "我确认原台本", "EP01")
        sheet = self.export("A01")
        self.adopt("A01", sheet["sha256"])
        self.tasks[0]["lines"][0]["performance"] = "句尾放轻"
        self.save()
        updated = self.export("A01")
        path = self.ep / "制作记录.yaml"
        record = yaml.safe_load(path.read_bytes())
        record["voice_adoptions"][0]["source_sha256"] = updated["source_sha256"]
        path.write_text(yaml.safe_dump(record, allow_unicode=True), encoding="utf-8")
        issues = self.cli("check", self.root)["pending"]
        self.assertTrue(any(item.get("path") == sheet["path"] and "依据" in item["reason"] for item in issues))

    def test_review_validates_the_identity_of_a_voice_sheet_before_finishing(self):
        stages.answer_stage(self.root, self.run_id, "human", "按原词排台本", "EP01")
        sheet = self.export("A01")
        review = stages.open_stage(self.root, "07", "EP01")["run_id"]
        stages.answer_stage(self.root, review, "human", "只核对这份台本", "EP01")
        contents = (self.root / sheet["path"]).read_bytes()
        other = views.voice_sheet_path("EP01", "A02", sheet["sha256"])
        path = self.root / other
        path.parent.mkdir()
        path.write_bytes(contents)
        with self.assertRaisesRegex(ValueError, "工单"):
            stages.finish_stage(self.root, review, other, "EP01", "human")
        self.assertEqual(project.open_record(self.root, "EP01")["stage_runs"][-1]["status"], "进行中")
        signed = stages.finish_stage(self.root, review, sheet["path"], "EP01", "human")
        self.assertEqual(signed["artifact"]["sha256"], sheet["sha256"])

    def test_independent_work_can_continue(self):
        self.tasks[1]["lines"][0]["line"] = "MISS"
        self.save()
        stages.answer_stage(self.root, self.run_id, "human", "先帮我排出第一段已经交回的台词", "EP01")
        self.assertTrue(self.export("A01")["ready"])
        self.assertIn("MISS", self.export("A02", ok=False))
        with self.assertRaises(ValueError):
            project.check_project(self.root)
        with self.assertRaises(ValueError):
            views.export_sheet(self.root, self.run_id, "voice", "EP01", task_id="../A01")
