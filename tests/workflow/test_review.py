"""从命令行入口核对离线副本，所有输入均为临时虚构作品。"""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from muxia import cli, project, stages, views


class OfflineReview(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.root = self.tmp / "站台"
        self.ep = "EP11"
        self.folder = self.root / "分集/EP11"
        self.env = patch.dict(os.environ, HOME=temp.name, USERPROFILE=temp.name)
        self.env.start()
        self.addCleanup(self.env.stop)
        project.init_project(self.root)
        project.add_episode(self.root, self.ep)
        self.script = self.folder / "剧本.fountain"
        self.script.write_bytes("[[line:L01]]\n@钟\n灯亮了。\n\n[[line:L02]]\n@秦\n我听到了。\n".encode())
        self.board = self.folder / "分镜.yaml"
        self.board.write_bytes(("shots:\n- id: S1\n  scene: 站台\n  line_ids: [L01]\n"
                                "  picture: {method: capture, intent: 看灯}\n"
                                "- {id: S2, scene: 车厢, picture: {method: existing, intent: 远景}}\n").encode())

    def invoke(self, action, *args, fail=None, group="review"):
        argv = [group, action, str(self.root), "--episode", self.ep, "--json", *map(str, args)]
        response = io.StringIO()
        with redirect_stdout(response), redirect_stderr(io.StringIO()):
            result = cli.main(argv)
        obj = json.loads(response.getvalue())
        if fail:
            self.assertEqual(result, 2, obj)
            self.assertIn(fail, obj["error"]["message"])
            return
        self.assertEqual(result, 0, obj)
        return obj["data"]

    def export(self, kind, name, *extra, fail=None):
        return self.invoke(kind, "--version", "v1", "--out", self.tmp/name, *extra, fail=fail)

    def verify(self, name, result, fail=None):
        return self.invoke("verify", "--bundle", self.tmp/name, "--expect", result["manifest_sha256"], fail=fail)

    def start(self, stage):
        run = stages.open_stage(self.root, stage, self.ep)["run_id"]
        stages.answer_stage(self.root, run, "human", "这轮我来。", self.ep)
        return run

    def page(self, name):
        page = (self.tmp/name/"index.html").read_text(encoding="utf-8")
        return json.loads(page.split('id="snapshot" type="application/json">')[1].split('</script>')[0])

    def tree(self):
        return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def test_unchanged_bytes_but_rebound_lines_require_new_review(self):
        raw = "@钟\n灯亮了。\n\n@秦\n我听到了。\n".encode()
        self.script.write_bytes(raw)
        run = self.start("02")
        binding = self.tmp/"index.yaml"

        def bind(pairs):
            binding.write_bytes(json.dumps(pairs).encode())
            self.invoke("bind", "--run", run, "--file", binding, "--decided-by", "human",
                        "--sha256", hashlib.sha256(raw).hexdigest(), group="script")
        bind({"L01": 1, "L02": 4})
        results = {kind: self.export(kind, kind) for kind in ("cue", "board")}
        self.start("03")
        for kind, result in results.items():
            self.assertTrue(self.verify(kind, result)["matched"])
        bind({"L01": 4, "L02": 1})
        for kind, result in results.items():
            self.verify(kind, result, fail="外置台词")
        self.assertEqual(self.script.read_bytes(), raw)
        self.export("board", "rebound")
        self.assertEqual(self.page("rebound")["shots"][0]["lines"][0]["speaker"], "秦")
        bind({"L01": 1})
        self.assertTrue(self.verify("board", results["board"])["matched"])
        self.verify("cue", results["cue"], fail="外置台词")

    def test_sheet_notes_keep_original_and_detect_conflict(self):
        sheet = views.export_sheet(self.root, self.start("03"), "storyboard", self.ep)["path"]
        original = self.tree()
        packet = self.export("board", "one", "--sheet", sheet)
        notes = self.tmp/"notes.json"
        row = dict(target="shot", object="S1", field="intent", base="看灯", value="侧身看灯", comment="看清表情")
        notes.write_bytes(json.dumps(dict(basis=packet["basis"], notes=[row])).encode())
        self.export("board", "two", "--sheet", sheet, "--notes", notes)
        self.assertEqual(original, self.tree())
        self.assertIsNone(self.page("one")["shots"][0]["image"])
        self.export("board", "one", fail="新目录")
        self.assertTrue(self.verify("one", packet)["matched"])
        self.board.write_bytes(self.board.read_bytes().replace("看灯".encode(), "挥手".encode()))
        self.export("board", "three", "--sheet", sheet, fail="冲突")
        self.export("board", "three", "--notes", notes, fail="旧批注")
        self.verify("one", packet, fail="来源已变")
        self.assertFalse((self.tmp/"three").exists())

    def test_revision_is_explicit_and_script_is_data(self):
        revised = self.folder/"试稿.fountain"
        revised.write_bytes('[[line:L03]]\n@秦\n</script><script>示例</script>\n'.encode())
        self.export("board", "review", "--line", "S2=L03", "--revision", "分集/EP11/试稿.fountain")
        row = self.page("review")["shots"][1]["lines"][0]
        self.assertTrue(row["revision"])
        self.assertIn("</script>", row["text"])
        html = (self.tmp/"review/index.html").read_text(encoding="utf-8")
        for forbidden in ("<script>示例", "getUserMedia", str(self.tmp)):
            self.assertNotIn(forbidden, html)
        self.export("cue", "trial", "--revision", "分集/EP11/试稿.fountain")
        self.assertEqual([r["id"] for r in self.page("trial")["lines"]], ["L03"])
        self.export("board", "unlinked", "--line", "S2=L03", fail="修订稿")

    def test_timed_cues_require_same_words_and_monotone_spans(self):
        sub = self.folder/"逐句.srt"
        sub.write_bytes(("1\n00:00:00,000 --> 00:00:01,250\n灯亮了。\n\n"
                         "2\n00:00:01,250 --> 00:00:02,000\n我听到了。\n").encode())
        self.export("cue", "timed", "--subtitles", "分集/EP11/逐句.srt")
        lines = self.page("timed")["lines"]
        self.assertEqual((lines[0]["end_ms"], lines[1]["start_ms"]), (1250, 1250))
        before = sub.read_bytes()
        for old, new in (("01,250 -->", "01,249 -->"), ("灯", "车")):
            sub.write_bytes(before.replace(old.encode(), new.encode()))
            self.export("cue", "other", "--subtitles", "分集/EP11/逐句.srt", fail="对应")

    def test_input_output_protection_and_read_only_inventory(self):
        folder = self.folder / "缓存"
        folder.mkdir()
        (folder / "a").write_bytes(b"xyz")
        (folder / "private").mkdir()
        (folder / "private/b").write_bytes(b"abc")
        original = self.tree()
        report = self.invoke("cache", "--dir", "分集/EP11/缓存")
        self.assertEqual((report["files"], report["bytes"], report["skipped"]), (1, 3, 1))
        self.export("cue", self.folder/"子目录", fail="新目录")
        for bad in ("../文件.fountain", "分集/EP11/private/b.fountain", "分集/EP01/稿.fountain"):
            self.export("cue", "blocked", "--revision", bad, fail="路径" if ".." in bad or "private" in bad else "分集")
        self.export("cue", "blocked", "--font", "系列设定/字.ttf", fail="许可")
        self.assertEqual(original, self.tree())
        self.assertFalse((self.tmp/"blocked").exists())

    def test_mapping_pins_both_files_and_independent_is_default(self):
        a, b = self.folder/"a.mp4", self.folder/"b.mp4"
        a.write_bytes(b"first")
        b.write_bytes(b"second")
        flags = ["--video", "分集/EP11/a.mp4", "--compare", "分集/EP11/b.mp4", "--compare-version", "横"]
        fake = dict(duration_ms=4000, has_audio=False, audio_tracks=0)
        with patch("muxia.review_media.probe", return_value=fake):
            self.export("watch", "separate", *flags)
            self.assertIsNone(self.page("separate")["sync"])
            m = self.folder/"对照.json"
            values = dict(primary_sha256=hashlib.sha256(a.read_bytes()).hexdigest(),
                          secondary_sha256=hashlib.sha256(b.read_bytes()).hexdigest(),
                          basis="已核对同底", points=[[0, 0], [3500, 3800]])
            m.write_bytes(json.dumps(values).encode())
            flags.extend(["--map", "分集/EP11/对照.json"])
            result = self.export("watch", "two", *flags, "--point", "100=开场")
            self.assertEqual(self.page("two")["sync"]["points"], values["points"])
            self.verify("two", result)
            copied = self.tmp/"two/media/002.mp4"
            copied.write_bytes(b"forged")
            self.verify("two", result, fail="副本已变化")
            copied.write_bytes(b.read_bytes())
            b.write_bytes(b"edited")
            self.verify("two", result, fail="来源已变")
            self.export("watch", "stale", *flags, fail="摘要")
            self.assertFalse((self.tmp/"stale").exists())

    def test_plan_keeps_unset_duration_and_requires_updated_sheet(self):
        self.board.write_bytes(("shots:\n- id: S1\n  scene: 站台\n  planned_duration_s: 1.25\n"
                                "  picture: {method: capture, intent: 出站}\n"
                                "- id: S2\n  scene: 街口\n  transition_in: {from: S1, kind: 淡入}\n"
                                "  picture: {method: composite, intent: 走远}\n").encode())
        sheet = views.export_sheet(self.root, self.start("03"), "storyboard", self.ep)["path"]
        self.export("board", "shots", "--sheet", sheet)
        first, last = self.page("shots")["shots"]
        self.assertEqual((first["method"], first["planned_duration_s"]), ("实拍", 1.25))
        self.assertEqual(last["transition"], {"from": "S1", "kind": "淡入"})
        self.assertIsNone(last["planned_duration_s"])
        self.board.write_bytes(self.board.read_bytes().replace(b"1.25", b"1.5"))
        self.export("board", "retimed", "--sheet", sheet, fail="冲突")

    def test_inventory_duplicates_and_interrupted_read(self):
        folder = self.folder / "缓存"
        (folder/"子目录").mkdir(parents=True)
        for name, value in (("A", b"one"), ("子目录/B", b"one"), ("C", b"two"), ("D", b"")):
            (folder/name).write_bytes(value)
        before = self.tree()
        name = "分集/EP11/缓存"
        result = self.invoke("cache", "--dir", name)
        self.assertEqual((result["files"], result["bytes"], result["skipped"]), (4, 9, 0))
        self.assertEqual(result["duplicates"], [dict(sha256=hashlib.sha256(b"one").hexdigest(),
                                                     bytes_each=3, paths=[name+"/A", name+"/子目录/B"])])
        self.assertEqual(result["empty"], [name+"/D"])
        with patch("muxia.review.hashlib.file_digest", side_effect=PermissionError):
            failed = self.invoke("cache", "--dir", name)
        self.assertEqual(failed["duplicates"], [])
        self.assertEqual({w["path"] for w in failed["warnings"]}, {name+"/A", name+"/子目录/B", name+"/C"})
        self.assertEqual(before, self.tree())

    def test_webvtt_blank_lines_and_misbound_word(self):
        captions = self.folder/"字幕.vtt"
        content = ("WEBVTT\n\n\n\n00:00:00.000 --> 00:00:01.000\n灯亮了。\n\n"
                   "00:00:01.000 --> 00:00:02.000\n我听到了。")
        captions.write_bytes(content.encode())
        self.export("cue", "vtt", "--subtitles", "分集/EP11/字幕.vtt")
        self.assertEqual(len(self.page("vtt")["lines"]), 2)
        captions.write_bytes(content.replace("00:00:00.000", "L02\n00:00:00.000").encode())
        self.export("cue", "misbound", "--subtitles", "分集/EP11/字幕.vtt", fail="对应")

    def test_explicit_ids_differ_from_ordinary_caption_numbers(self):
        path = self.folder/"逐句.vtt"
        args = ["--subtitles", "分集/EP11/逐句.vtt"]
        raw = ("WEBVTT\n\n1\n00:00:00.000 --> 00:00:01.000\n灯亮了。\n\n"
               "2\n00:00:01.000 --> 00:00:02.000\n我听到了。")
        path.write_bytes(raw.encode())
        self.export("cue", "numbers", *args)
        self.export("cue", "wrong", *args, "--line-ids", fail="对应")
        path.write_bytes(raw.replace("\n1\n", "\nL01\n").replace("\n2\n", "\nL02\n").encode())
        self.export("cue", "ids", *args, "--line-ids")
        self.assertEqual(self.page("ids")["lines"][1]["id"], "L02")

    def test_linked_review_and_detached_inspection(self):
        video = self.folder/"片.mp4"
        video.write_bytes(b"clip")
        captions = self.folder/"文.srt"
        captions.write_bytes("1\n00:00:01,033 --> 00:00:02,000\n等车\n".encode())
        movie, subs, board = (hashlib.sha256(p.read_bytes()).hexdigest() for p in (video, captions, self.board))
        plan = dict(project_id=project.open_record(self.root)["project_id"], episode=self.ep,
                    version="v1", title="等车", video_sha256=movie, subtitles_sha256=subs,
                    subtitle_frames=dict(video_sha256=movie, subtitles_sha256=subs, frames=[[31, 60]]),
                    board_sha256=board, chapters=[[0, "站台"]],
                    shots=[dict(id="S1", start_ms=0, end_ms=2000), dict(id="S2", start_ms=2000, end_ms=4000)],
                    lines=[dict(id="Q1", shot="S1", start_ms=1033, end_ms=2000, text="等车")])
        file = self.tmp/"plan.json"
        def build(name, fail=None, exact=True):
            file.write_bytes(json.dumps(plan).encode())
            probe = dict(duration_ms=4000, has_audio=False, audio_tracks=0, frames=120,
                         fps=30, fps_text="30/1", cfr=exact)
            with patch("muxia.review_media.probe", return_value=probe):
                return self.export("desk", name, "--plan", file, "--video", "分集/EP11/片.mp4",
                                   "--subtitles", "分集/EP11/文.srt", "--burned-in", fail=fail)
        original = self.tree()
        bundle = build("new")
        self.assertEqual(original, self.tree())
        data = self.page("new")
        self.assertTrue(data["burned_in"])
        self.assertEqual(data["shots"][0]["lines"], data["lines"])
        self.assertEqual((data["subtitles"][0]["start_ms"], data["subtitles"][0]["frame"]), (1033, 31))
        self.assertTrue(self.verify("new", bundle)["matched"])
        build("vfr", "固定帧率", exact=False)
        plan["subtitle_frames"]["frames"][0][0] = 30
        build("bad", "帧号")
        plan.pop("subtitle_frames")
        plan["lines"][0]["shot"] = "S2"
        build("wrong", "越界")
        plan["episode"] = "EP12"
        build("other", "集号")
        video.write_bytes(b"edit")
        self.verify("new", bundle, fail="来源已变")
        folder = self.tmp/"new"
        args = ["review", "inspect", "--bundle", str(folder), "--expect", bundle["manifest_sha256"], "--json"]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(args), 0)
        result = json.loads(out.getvalue())["data"]
        self.assertTrue(result["copies_matched"])
        self.assertNotIn("matched", result)
        (folder/"watch.html").write_bytes(b"changed")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(args), 2)

    def test_rebinding_during_verification(self):
        from muxia import manuscript, review
        raw = "@钟\n灯亮了。\n\n@秦\n我听到了。\n".encode()
        self.script.write_bytes(raw)
        run = self.start("02")
        digest = hashlib.sha256(raw).hexdigest()
        manuscript.bind(self.root, self.ep, run, "human", digest, {"L01": 1, "L02": 4})
        result = self.export("board", "old")
        check = review._unchanged

        def race(*args):
            check(*args)
            manuscript.bind(self.root, self.ep, run, "human", digest, {"L01": 4, "L02": 1})

        with patch.object(review, "_unchanged", side_effect=race):
            self.verify("old", result, fail="外置台词")

    def test_links_and_partial_failure_leave_no_bundle(self):
        with patch("muxia.review_page.render", side_effect=ValueError("模拟中断")):
            self.export("board", "broken", fail="模拟中断")
        self.assertFalse((self.tmp/"broken").exists())
        self.assertEqual([], list(self.tmp.glob(".muxia-create-*")))
        if os.name == "posix":
            pointer = self.folder/"链接.fountain"
            pointer.symlink_to(self.script)
            self.export("cue", "out", "--revision", "分集/EP11/链接.fountain", fail="链接")
            self.assertFalse((self.tmp/"out").exists())
