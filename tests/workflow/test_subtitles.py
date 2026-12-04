"""只用文本、假媒体字节与 mock，验证字幕、逐句录音和粗剪命令。"""
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from muxia import manuscript, media, project, prompts, render, speech, stages, storage, subtitles, views


class SubtitleAndLineVersions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "旧站房"
        project.init_project(self.root)
        project.add_episode(self.root, "EP01")
        self.ep = self.root / "分集/EP01"
        self.script = self.ep / "剧本.fountain"
        self.script.write_bytes(("[[line:L017]]\r\n@兰\r\n(轻声)\r\n你回来了。[[隐藏备注]]\r\n"
                                 "[[line:L018]]\r\n@旅客\r\n你回来了。\r\n再见 <A> & B。").encode("utf-8-sig"))
        self.six = self.open("06")
        self.task_path = self.ep / "提示词/语音任务.yaml"

    def open(self, phase):
        rid = stages.open_stage(self.root, phase, "EP01")["run_id"]
        stages.answer_stage(self.root, rid, "human", "我核对本轮样本", "EP01")
        return rid

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def timed(self, sid, line, a, b, **kw):
        return subtitles.set_cue(self.root, "EP01", self.six, sid, line, a, b, "human", **kw)

    def adopt(self, run):
        s = views.export_sheet(self.root, run, "voice", "EP01", task_id="VO")
        return stages.adopt_voice(self.root, "EP01", run, "VO", s["sha256"], "human")

    def test_sidecars_are_timed_escaped_clean_text_and_portable(self):
        source = self.script.read_bytes()
        self.timed("C2", "L018", 1250, 2200)
        self.timed("C1", "L017", 5, 1250)
        srt = subtitles.export(self.root, "EP01", self.six, "srt")
        web = subtitles.export(self.root, "EP01", self.six, "vtt")
        expected = "1\n00:00:00,005 --> 00:00:01,250\n你回来了。\n\n2\n00:00:01,250 --> 00:00:02,200\n你回来了。\n再见 &lt;A&gt; &amp; B。\n"
        self.assertEqual((self.root / srt["path"]).read_text(encoding="utf-8"), expected)
        vtt = (self.root / web["path"]).read_text(encoding="utf-8")
        self.assertTrue(vtt.startswith("WEBVTT\n\nC1\n00:00:00.005 --> 00:00:01.250"))
        self.assertNotIn("隐藏备注", vtt)
        self.assertEqual(self.script.read_bytes(), source)
        self.assertEqual(srt, subtitles.export(self.root, "EP01", self.six, "srt"))
        self.script.write_bytes(source.replace("再见".encode(), "一路平安".encode()))
        problems = media.check(self.root, "EP01")
        self.assertEqual([p["task"] for p in problems], ["C2"])
        with self.assertRaisesRegex(ValueError, "C2"):
            subtitles.export(self.root, "EP01", self.six, "vtt")
        self.timed("C2", "L018", 1250, 2250)
        self.assertNotEqual(srt["sha256"], subtitles.export(self.root, "EP01", self.six, "srt")["sha256"])
        self.assertEqual((self.root / srt["path"]).read_text(encoding="utf-8"), expected)

    def test_hand_edit_add_row_replay_and_stale_source(self):
        first = media.handoff(self.root, "EP01", self.six)
        returned = storage.read_yaml(self.root / first["path"])
        self.assertEqual(returned["subtitle_lines"]["L017"]["text"], "你回来了。")
        returned["edit"]["subtitles"] = [{"id":"C1","line":"L017","start_ms":0,"end_ms":600}]
        back = self.root.parent / "回传.yaml"
        self.write(back, returned)
        one = media.receive(self.root, "EP01", self.six, back, "human")
        self.assertEqual(one, media.receive(self.root, "EP01", self.six, back, "human"))
        before = (self.ep / "剪辑.yaml").read_bytes()
        self.script.write_text(self.script.read_text(encoding="utf-8-sig").replace("你回来了。","你到了。"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "交接台词"):
            media.receive(self.root, "EP01", self.six, back, "human")
        self.assertEqual((self.ep / "剪辑.yaml").read_bytes(), before)

    def test_anchored_timing_and_optional_mp4_stream(self):
        fake = self.ep / "素材/蓝板.mp4"
        fake.parent.mkdir()
        fake.write_bytes(b"mock video")
        info = {"streams":["video"], "duration_ms":2000, "streams_ms":{"video":2000}}
        five = self.open("05")
        with patch.object(media, "_probe", return_value=info):
            asset = media.register(self.root,"EP01",five,"V","v1","分集/EP01/素材/蓝板.mp4","capture")
        row = {"id":"P","asset":"V","version":"v1","stream":"video","source_in_ms":100,
               "source_out_ms":1100,"timeline_ms":0,"track":"picture"}
        self.write(self.ep/"剪辑.yaml",{"timebase":"ms","placements":[row]})
        self.timed("C1","L017",100,600,placement="P")
        edit = media._edit(self.root,"EP01")
        edit["placements"][0]["source_in_ms"] = 90
        self.write(self.ep/"剪辑.yaml",edit)
        self.assertIn("时序已变", subtitles.check(self.root,"EP01",edit)[0]["reason"])
        self.timed("C1","L017",120,620)
        self.assertEqual(media._edit(self.root,"EP01")["subtitles"][0]["placement"],"P")
        duration = 1010
        def inspect(path):
            return info if Path(path).resolve() == fake.resolve() else {"streams":["video","audio"], "duration_ms":duration}
        def fake_run(cmd, **options):
            if cmd[0] == "ffprobe":
                self.assertIn("s",cmd)
                return SimpleNamespace(returncode=0, stdout='{"streams":[{"codec_name":"mov_text"}]}', stderr="")
            self.assertEqual(cmd[0],"ffmpeg")
            has_sub = "mov_text" in cmd
            if has_sub:
                self.assertIn("1:s:0", cmd)
                sfile=Path(cmd[cmd.index("srt")+2])
                self.assertIn("你回来了。",sfile.read_text(encoding="utf-8"))
            Path(cmd[-1]).write_bytes(b"with captions" if has_sub else b"no captions")
            return SimpleNamespace(returncode=0,stdout="",stderr="")
        with patch.object(media,"_probe",side_effect=inspect), patch.object(render.subprocess,"run",side_effect=fake_run) as cli:
            plain=render.roughcut(self.root,"EP01",self.six,64,48,25)
            captioned=render.roughcut(self.root,"EP01",self.six,64,48,25,with_subtitles=True)
            self.assertNotEqual(plain["path"],captioned["path"])
            self.assertEqual(cli.call_count,3)
            receipts=storage.read_yaml((self.root/captioned["path"]).with_name("导出记录.yaml"))
            self.assertIn("subtitle_sha256",receipts["basis"])
            self.assertEqual(render.roughcut(self.root,"EP01",self.six,64,48,25,with_subtitles=True),captioned)
            self.assertEqual(cli.call_count,3)
        from muxia import delivery
        plain_file = {"path":plain["path"],"sha256":plain["sha256"]}
        caption_file = {"path":captioned["path"],"sha256":captioned["sha256"]}
        before, issues, _, _ = delivery._edit_basis(self.root,"EP01",plain_file)
        self.assertEqual(issues,[])
        self.assertEqual(delivery._edit_basis(self.root,"EP01",caption_file)[1],[])
        self.timed("C1","L017",140,640)
        self.assertEqual(delivery._edit_basis(self.root,"EP01",plain_file)[:2],(before,[]))
        self.assertIn("字幕",delivery._edit_basis(self.root,"EP01",caption_file)[1])
        self.assertEqual(asset["version"],"v1")

    def test_unmodified_line_cache_reused_after_other_line_adopted(self):
        four, five = self.open("04"), self.open("05")
        task = {"id":"VO","target":{"mode":"generic"},"parameters":{"speed":1.0},
                "lines":[{"line":"L017"},{"line":"L018","performance":"轻声"}]}
        self.write(self.task_path,{"tasks":[task]})
        original=self.adopt(four)
        def speak(text,voice,path):
            (path/"试读.aiff").write_bytes(("mock "+text).encode())
        def synth(line, adopt):
            return speech.synthesize(self.root,"EP01",five,"VO",line,adopt["sha256"],"测试声音")
        with patch.object(speech,"_speak",side_effect=speak) as engine, patch.object(media,"_probe",return_value={
                "streams":["audio"],"streams_ms":{"audio":200},"duration_ms":200}):
            a=synth("L017",original)
            b=synth("L018",original)
            raw = self.script.read_bytes()
            original_text = raw.decode("utf-8-sig")
            self.script.write_text(original_text.split("[[line:L018]]")[0], encoding="utf-8")
            self.assertEqual(synth("L017",original), a)
            self.assertEqual([r["task"] for r in media.check(self.root,"EP01")], [b["id"]])
            self.script.write_bytes(raw)
            task["lines"][1]["performance"]="在句尾收住"
            self.write(self.task_path,{"tasks":[task]})
            issue=media.check(self.root,"EP01")
            self.assertEqual([r["task"] for r in issue],[b["id"]])
            new=self.adopt(four)
            self.assertEqual(a,synth("L017",new))
            b2=synth("L018",new)
            self.assertNotEqual(b2["id"],b["id"])
            self.assertEqual(engine.call_count,3)
            self.assertEqual(a["origin"]["sha256"],original["sha256"])
            self.assertEqual(prompts.voice_origin(self.root,"EP01","VO","L017",original["sha256"]),a["origin"])
            self.assertEqual([r["task"] for r in media.check(self.root,"EP01")],[b["id"]])
        task["parameters"]["speed"]=0.5
        self.write(self.task_path,{"tasks":[task]})
        self.assertIn(a["id"],[r["task"] for r in media.check(self.root,"EP01")])

    def test_indexed_original_and_pending_facts(self):
        script="@甲\n七束光。\n".encode("utf-8-sig")
        self.script.write_bytes(script)
        import hashlib
        two=self.open("02")
        manuscript.bind(self.root,"EP01",two,"human",hashlib.sha256(script).hexdigest(),{"L1":1})
        self.write(self.root/"系列设定/系列设定.yaml",{"characters":{},"world":{},"facts":{
            "F1":{"claim":"七束光。","source":"测试记录","verification":"pending"}}})
        manuscript.link_facts(self.root,"EP01",two,"human","L1",["F1"])
        self.timed("C1","L1",0,200)
        with self.assertRaisesRegex(ValueError,"事实依据待核"):
            subtitles.export(self.root,"EP01",self.six,"srt")
        self.write(self.task_path,{"tasks":[{"id":"VO","target":{"mode":"manual"},"lines":[{"line":"L1"}]}]})
        task=prompts.load_voice(self.root,"EP01")["VO"]
        self.assertFalse(task["ready"])
        self.assertIn("F1",prompts.render_voice(task))
        self.write(self.root/"系列设定/系列设定.yaml",{"characters":{},"world":{},"facts":{
            "F1":{"claim":"七束光。","source":"测试记录","verification":"verified"}}})
        self.assertIn("七束光。",(self.root/subtitles.export(self.root,"EP01",self.six,"srt")["path"]).read_text())
        self.assertEqual(self.script.read_bytes(),script)

    def test_editor_dropping_anchor_fields_preserves_timing_dependency(self):
        edit = {"timebase": "ms", "placements": [
            {"id":"CL","asset":"V","version":"v1","stream":"video","source_in_ms":0,
             "source_out_ms":1000,"timeline_ms":0,"track":"picture"}]}
        self.write(self.ep / "剪辑.yaml", edit)
        self.timed("C1","L017",20,220,placement="CL")
        old = media._edit(self.root,"EP01")
        envelope = subtitles.handoff(self.root,"EP01",old)
        returned = media._edit(self.root,"EP01")
        row = returned["subtitles"][0]
        row.pop("placement")
        row.pop("placement_sha256")
        subtitles.receive(self.root,"EP01",old,returned,envelope)
        self.assertEqual(row,old["subtitles"][0])
        row.pop("placement")
        row.pop("placement_sha256")
        returned["placements"][0]["timeline_ms"] += 100
        with self.assertRaisesRegex(ValueError,"绑定已过期"):
            subtitles.receive(self.root,"EP01",old,returned,envelope)

    def test_malformed_dialogue_only_marks_affected_subtitle(self):
        self.timed("C1","L017",0,300)
        self.timed("C2","L018",301,600)
        text = self.script.read_text(encoding="utf-8-sig").replace("@旅客","无效说话人行")
        self.script.write_text(text,encoding="utf-8")
        issues = subtitles.check(self.root,"EP01",media._edit(self.root,"EP01"))
        self.assertEqual([r["task"] for r in issues],["C2"])
