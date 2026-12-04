"""Fountain 注记应留在作者原稿里，拍摄单读到完整的对白。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from muxia import project, stages, storage, views
from muxia.screenplay import marked_lines


class FountainNotesTest(unittest.TestCase):
    def test_optional_episode_template_has_no_spoken_lines_until_filled(self):
        template = (storage.ROOT / "templates/episode/剧本.fountain").read_text(encoding="utf-8")
        self.assertEqual(marked_lines(template), {})
        with TemporaryDirectory() as directory:
            root = Path(directory) / "单人短片"
            project.init_project(root)
            project.add_episode(root, "EP01")
            script = root / "分集/EP01/剧本.fountain"
            self.assertFalse(script.exists())
            filled = (template.replace("{台词编号}", "L017").replace("{说话人}", "林")
                      .replace("{逐字台词}", "我来开门。"))
            script.write_text(filled, encoding="utf-8")
            self.assertEqual(marked_lines(script.read_text(encoding="utf-8")), {"L017": "林　我来开门。"})

    def test_unfilled_template_is_not_a_finished_screenplay(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "无对白短片"
            project.init_project(root)
            project.add_episode(root, "EP01")
            relative = "分集/EP01/剧本.fountain"
            script = root / relative
            template = (storage.ROOT / "templates/episode/剧本.fountain").read_text(encoding="utf-8-sig")
            script.write_bytes(template.replace("\n", "\r\n").encode("utf-8-sig"))
            run = stages.open_stage(root, "02", "EP01")["run_id"]
            stages.answer_stage(root, run, "human", "这一集我写纯动作场。", "EP01")
            with self.assertRaisesRegex(ValueError, "未填写"):
                stages.finish_stage(root, run, relative, "EP01", "human")
            original = ".走廊 - 白天\r\n\r\n她把钥匙放回窗台。\r\n".encode("utf-8-sig")
            script.write_bytes(original)
            self.assertEqual(stages.finish_stage(root, run, relative, "EP01", "human")["status"], "已完成")
            self.assertEqual(script.read_bytes(), original)

    def test_notes_between_and_within_lines(self):
        text = (
            "[[line:L1]]\n[[说话人备注]]\n@旁白 (V.O.)\n(轻声)\n"
            "第一行。\n  [[问录音师]]  \n[[导演笔记：\n[[line:HIDDEN]]\n这里不念]]\n"
            "我[[服装：\n蓝衣]]记得。[[待核]][[另一条]]\n最后一行。\n"
            "[[line:L2]]\nLIN\n最后一行。\n"
        )
        self.assertEqual(marked_lines(text), {
            "L1": "旁白 (V.O.)　第一行。\n我记得。\n最后一行。",
            "L2": "LIN　最后一行。",
        })

    def test_real_blank_still_ends_dialogue_and_unclosed_note_has_location(self):
        self.assertEqual(marked_lines("[[line:X]]\n@小林\n再见。\n[[注记]]\n\n她离开房间。"),
                         {"X": "小林　再见。"})
        with self.assertRaisesRegex(ValueError, "第 3 行.*未闭合"):
            marked_lines("[[line:X]]\n@小林\n别走。[[待核\n隐藏内容")
        with self.assertRaisesRegex(ValueError, "X 重复"):
            marked_lines("[[line:X]]\n@小林\n别走。\n[[line:X]]\n@林\n等。")

    def test_omitted_passages_do_not_speak_or_claim_line_ids(self):
        text = ("/*\n[[line:L1]]\n@兰\n删去的整场。\n*/\n"
                "[[line:L1]]\n@兰\n我/*删掉\n这一段*/回来。\n"
                "/*整行略去*/\n还有[[注记里写 /*]]一句。")
        self.assertEqual(marked_lines(text), {"L1": "兰　我回来。\n还有一句。"})
        with self.assertRaisesRegex(ValueError, "第 3 行.*未闭合"):
            marked_lines("[[line:X]]\n@兰\n说完。/*未结束")

    def test_shooting_sheet_keeps_spoken_text_and_original_bytes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "清晨站台"
            project.init_project(root)
            project.add_episode(root, "EP01")
            folder = root / "分集/EP01"
            manuscript = ("[[line:L1]]\r\n@旁白 (V.O.)\r\n第一行。[[现场隐注]]\r\n"
                          "[[多行\r\n制片批注]]\r\n第二行。\r\n"
                          "[[line:L2]]\r\n@林\r\n我到了。\r\n").encode("utf-8-sig")
            script = folder / "剧本.fountain"
            script.write_bytes(manuscript)
            (folder / "分镜.yaml").write_text(
                "shots:\n- id: SH01\n  scene: SC01\n"
                "  picture: {method: capture, intent: 两人在站台相遇}\n  line_ids: [L1, L2]\n",
                encoding="utf-8",
            )
            run_id = stages.open_stage(root, "04", "EP01")["run_id"]
            stages.answer_stage(root, run_id, "ai", "请整理现场拍摄单", "EP01")
            output = views.export_sheet(root, run_id, "shooting", "EP01")
            sheet = (root / output["path"]).read_text(encoding="utf-8")
            self.assertIn("L1 · 旁白 (V.O.)　第一行。<br>第二行。<br>L2 · 林　我到了。", sheet)
            for inner in ("现场隐注", "制片批注", "[["):
                self.assertNotIn(inner, sheet)
            self.assertEqual(script.read_bytes(), manuscript)
