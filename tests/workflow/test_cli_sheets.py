import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts/muxia_cli.py"


class WorksheetCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name)
        self.project = self.cwd / "旧站房 Mei's 试片"
        self.cli("init", self.project)
        self.cli("episode", "add", self.project, "--episode", "EP01")

    def cli(self, *args, ok=True):
        process = subprocess.run(
            [sys.executable, str(CLI), *map(str, args), "--json"], cwd=self.cwd,
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(process.returncode == 0, ok, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["api_version"], 1)
        if not ok:
            self.assertTrue(result["error"]["code"])
            self.assertTrue(process.stderr.strip())
            return result["error"]
        return result["data"]

    def test_brief_from_another_directory_and_annotations(self):
        p = self.project
        r = self.cli("stage", "open", p, "--stage", "01")["run_id"]
        export = ("export", p, "--run", r, "--kind", "brief")
        self.cli(*export, ok=False)
        self.assertFalse((p / "工作单").exists())
        self.cli("stage", "answer", p, "--run", r, "--mode", "ai", "--reply", "用一部手机完成")
        (p / "立项稿.yaml").write_text("premise: 候车室里的告别\nconstraints: [一部手机]\n", encoding="utf-8")
        first = self.cli(*export)
        sheet = p / first["path"]
        self.assertIn("候车室里的告别", sheet.read_text(encoding="utf-8"))
        self.assertEqual(first, self.cli(*export))
        sheet.write_text("现场笔记。", encoding="utf-8")
        self.cli(*export, ok=False)
        self.assertEqual(sheet.read_text(encoding="utf-8"), "现场笔记。")
        (p / "立项稿.yaml").write_text("premise: 旧钥匙找到了失主\n", encoding="utf-8")
        self.assertNotEqual(first["path"], self.cli(*export)["path"])
        finished = self.cli("stage", "finish", p, "--run", r, "--artifact", "立项稿.yaml", "--decided-by", "ai")
        self.assertEqual(finished["artifact"]["sha256"], hashlib.sha256((p / "立项稿.yaml").read_bytes()).hexdigest())
        self.assertEqual([finished], self.cli("status", p)["stage_runs"])

    def test_shooting_order_referenced_dialogue_and_empty_shots(self):
        p = self.project
        ep = p / "分集/EP01"
        r = self.cli("stage", "open", p, "--episode", "EP01", "--stage", "04")["run_id"]
        self.cli("stage", "answer", p, "--episode", "EP01", "--run", r, "--mode", "ai", "--reply", "你来整理拍摄单")
        export = ("export", p, "--episode", "EP01", "--kind", "shooting", "--run", r)
        self.cli(*export, ok=False)
        shots = [
            {"id": "SH01", "scene": "SC01", "shoot_order": 2, "line_ids": ["L017"],
             "picture": {"method": "capture", "intent": "人物进站"}},
            {"id": "SH02", "scene": "SC01", "shoot_order": 1, "picture": {"method": "composite", "intent": "举起钥匙"}},
            {"id": "SH03", "scene": "SC02", "picture": {"method": "generate", "intent": "城外站台"}},
        ]
        (ep / "分镜.yaml").write_text(yaml.safe_dump({"shots": shots}, allow_unicode=True), encoding="utf-8")
        self.cli(*export, ok=False)
        script = ep / "剧本.fountain"
        script.write_bytes("[[line:L017]]\r\n\r\n@旁白 (V.O.)\r\n要走了吗？\r\n\r\n[[line:L018]]\r\n\r\n@妈妈\r\n要走了吗？\r\n".encode("utf-8-sig"))
        first = self.cli(*export)
        text = (p / first["path"]).read_text(encoding="utf-8")
        self.assertLess(text.index("| SH02"), text.index("| SH01"))
        self.assertIn("旁白 (V.O.)　要走了吗？", text)
        self.assertIn("另行取得的画面：SH03", text)
        self.assertNotIn("妈妈", text)
        script.write_text(script.read_text(encoding="utf-8-sig").replace("要走了吗？", "等到了。", 1), encoding="utf-8")
        updated = self.cli(*export)
        self.assertNotEqual(first["source_sha256"], updated["source_sha256"])
        self.assertIn("等到了。", (p / updated["path"]).read_text(encoding="utf-8"))
        script.unlink()
        self.cli("check", p, "--episode", "EP01", ok=False)

    def test_status_usage_errors_and_pending_audio(self):
        self.assertEqual("usage_error", self.cli("stage", "answer", self.project, "--mode", "wrong", ok=False)["code"])
        ep = self.project / "分集/EP01"
        board = {"shots": [{"id": "SH01", "scene": "SC01", "picture": {"method": "existing", "intent": "旧照片"}}],
                 "sound_cues": [{"id": "VO01", "kind": "narration", "source": "recorded", "line": "L01"}]}
        (ep / "分镜.yaml").write_text(yaml.safe_dump(board, allow_unicode=True), encoding="utf-8")
        self.assertEqual(self.cli("check", self.project)["pending"][0]["line_ids"], ["L01"])
        (ep / "剧本.fountain").write_text("[[line:L01]]\n\nLIN\n明天在这里见。\n", encoding="utf-8")
        self.assertNotIn("pending", self.cli("check", self.project))
